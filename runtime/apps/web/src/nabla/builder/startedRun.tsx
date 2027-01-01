import type { NablaBuildToolName } from "@nabla-engine/contracts";
import { CheckIcon, CircleAlertIcon } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";

import { Button } from "../../components/ui/button";
import { MenuRadioGroup, MenuRadioItem } from "../../components/ui/menu";
import { Skeleton } from "../../components/ui/skeleton";
import { Spinner } from "../../components/ui/spinner";
import { CardFoot } from "../inlineCard/CardFoot";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import type { NablaComputer } from "../nablaComputers";
import { openInNabla } from "../nablaOpen";
import { nablaViewPath } from "../nablaViews";
import { useChatRouter } from "../native/chatRouter";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import { outcomeMark } from "./buildCard.logic";
import type { NablaSwarmHost, SwarmAccess, SwarmCardRef, SwarmLook, SwarmRun } from "./builderHost";
import { BuildFrame, type BuildText, BuildTexts, Control, Note } from "./parts";
import { standing } from "./swarmCard.logic";
import {
  type BuildCardState,
  type BuildProblem,
  isUnreached,
  problemLine,
  reasonOf,
} from "./useBuildCard";
import { useHostSource } from "./useHostSource";

// What the cards share that start a run and then follow it: a swarm's and a test's.

/** What Nabla says about the run of a card. */
export interface Looked {
  readonly host: NablaSwarmHost | undefined;
  readonly look: SwarmLook | null;
  readonly run: SwarmRun | null;
  /** Whether the person started it, in this window or another one. */
  readonly started: boolean;
  readonly failed: boolean;
  /** Why Nabla couldn't be asked, where it is known; otherwise empty. */
  readonly why: string;
  readonly retry: (() => void) | undefined;
}

export function useStartedRun(card: BuildCardState, at: SwarmCardRef): Looked {
  const host = card.builder?.swarm;
  const source = host?.look(at);
  const look = useHostSource(source);
  const run = look?.data?.run ?? null;
  const replied = outcomeMark(card.reply) === "ok";
  const unseen = replied && look?.phase === "ready" && run === null;
  const lookedAgain = useRef(false);
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- 다른 창에서 시작한 것은 이 창이 읽은 뒤에 섰으므로 한 번만 다시 읽는다.
  useEffect(() => {
    if (!unseen || lookedAgain.current) return;
    lookedAgain.current = true;
    source?.retry();
  }, [unseen, source]);
  return {
    host,
    look: look?.data ?? null,
    run,
    started: replied || run !== null,
    failed: look?.phase === "failed" || unseen,
    why: reasonOf(look?.error),
    retry: source?.retry,
  };
}

/** The last value there was, while the next one loads. */
export function useKept<T>(value: T | null): T | null {
  const [kept, setKept] = useState(value);
  if (value !== null && value !== kept) setKept(value);
  return value ?? kept;
}

export function Heading(props: { readonly children: string; readonly note?: string | undefined }) {
  return (
    <div className="flex min-w-0 items-baseline justify-between gap-2 text-xs text-muted-foreground">
      <h3 className="truncate font-medium">{props.children}</h3>
      {props.note ? <span className="shrink-0">{props.note}</span> : null}
    </div>
  );
}

const ACCESS: ReadonlyArray<SwarmAccess> = ["read", "edits", "full"];

/** What the agents may do, as a word on the card's last line. */
export function AccessControl(props: {
  readonly access: SwarmAccess;
  readonly onChange: ((access: SwarmAccess) => void) | undefined;
}) {
  const { access, onChange } = props;
  const copy = useInlineCardCopy();
  const words = copy.swarm.access;
  return (
    <Control
      label={words[access]}
      name={`${copy.permissions}: ${words[access]}`}
      menu={
        onChange && (
          <MenuRadioGroup value={access} onValueChange={onChange}>
            {ACCESS.map((value) => (
              <MenuRadioItem key={value} value={value} closeOnClick>
                {words[value]}
              </MenuRadioItem>
            ))}
          </MenuRadioGroup>
        )
      }
    />
  );
}

/** What the person pressed didn't go through. */
export function PressFailed(props: {
  readonly problem: BuildProblem;
  readonly onRetry?: (() => void) | undefined;
}) {
  const { problem } = props;
  return (
    <NablaErrorState
      title={problemLine(problem)}
      detail={problem.unreached ? "" : problem.detail}
      onRetry={props.onRetry}
    />
  );
}

/**
 * Work that is paid per use waits for the person, who then presses the same button again. They
 * approve it in the Inbox of the computer it runs on.
 */
export function ApproveCost({ computer }: { readonly computer: NablaComputer | null }) {
  const { swarm } = useInlineCardCopy();
  const router = useChatRouter();
  if (computer !== null) return <Note title={swarm.approveOn(computer.name)} />;
  return (
    <Note title={swarm.approve}>
      <Button
        variant="outline"
        size="sm"
        onClick={() => void router.navigate({ to: nablaViewPath("inbox") })}
      >
        {swarm.openInbox}
      </Button>
    </Note>
  );
}

/** What a card calls its run. */
interface RunWords {
  /** What it does now, where that isn't what a swarm does then. */
  readonly phases: Readonly<Record<string, string>>;
  readonly progress: (done: number, total: number) => string;
  readonly lookFailed: string;
  readonly stopFailed: string;
  readonly resumeFailed: string;
}

/** What a run leads to, for the person to press once it is over. */
interface Next {
  readonly label: string;
  readonly failed: string;
  readonly press: () => Promise<void>;
}

/** The card once its run is started: how far it is, what to press, and what comes of it. */
export function StartedRun(props: {
  readonly tool: NablaBuildToolName;
  readonly title: string;
  readonly card: BuildCardState;
  readonly at: SwarmCardRef;
  readonly looked: Looked;
  readonly words: RunWords;
  /** What the person can read in full. */
  readonly texts?: ReadonlyArray<BuildText>;
  readonly next?: Next | undefined;
  readonly children?: ReactNode;
}) {
  const { title, card, at, words, texts = [], next } = props;
  const { host, run, failed, why, retry } = props.looked;
  const { computer } = card;
  const copy = useInlineCardCopy();
  const { swarm } = copy;
  const [doing, setDoing] = useState(false);
  const [trouble, setTrouble] = useState<"approve" | BuildProblem | null>(null);
  const act = async (failure: string, change: () => Promise<string | null | void>) => {
    if (doing) return;
    setDoing(true);
    setTrouble(null);
    try {
      if ((await change()) === null) setTrouble("approve");
    } catch (error) {
      const unreached = isUnreached(error);
      const said = error instanceof Error ? error.message : "";
      setTrouble({ title: failure, detail: unreached ? reasonOf(error) : said, unreached });
    }
    setDoing(false);
  };
  const answers =
    run === null || host === undefined ? null : run.status === "running" ? (
      <Button
        variant="ghost-muted"
        size="sm"
        disabled={doing}
        onClick={() => void act(words.stopFailed, () => host.stop(at))}
      >
        <span className="text-sm">{swarm.stop}</span>
      </Button>
    ) : run.canResume ? (
      <NablaApprovalActions
        settled
        approve={{
          label: swarm.resume,
          disabled: doing,
          onClick: () => void act(words.resumeFailed, () => host.resume(at)),
        }}
      />
    ) : next ? (
      <NablaApprovalActions
        settled
        approve={{
          label: next.label,
          disabled: doing,
          onClick: () => void act(next.failed, next.press),
        }}
      />
    ) : null;
  return (
    <BuildFrame
      tool={props.tool}
      place={computer && copy.runsOn(computer.name)}
      foot={
        answers === null && texts.length === 0 ? undefined : (
          <CardFoot answers={answers}>
            {texts.length === 0 ? null : <BuildTexts texts={texts} />}
          </CardFoot>
        )
      }
    >
      <div className="flex min-w-0 items-center gap-2">
        <p className="min-w-0 flex-1 truncate text-base font-medium text-foreground">{title}</p>
        {/* Nabla opens only this computer's runs. */}
        {run && host && computer === null ? (
          <Button
            variant="outline"
            size="sm"
            aria-label={swarm.openRun(title)}
            onClick={() => openInNabla({ place: "runs", runId: run.id })}
          >
            <span className="text-sm">{swarm.open}</span>
          </Button>
        ) : null}
      </div>
      {run !== null ? (
        <Standing run={run} words={words} slowed={computer ? swarm.slowedThere : swarm.slowed} />
      ) : host === undefined ? (
        <Note title={copy.notHere} />
      ) : failed ? (
        <NablaErrorState title={why || words.lookFailed} onRetry={retry} />
      ) : (
        <Skeleton className="h-10" aria-label="Loading" />
      )}
      {props.children}
      {trouble === "approve" ? (
        <ApproveCost computer={computer} />
      ) : trouble !== null ? (
        <PressFailed problem={trouble} />
      ) : card.problem !== null && card.resend ? (
        <NablaErrorState title={card.problem.title} onRetry={card.resend} />
      ) : null}
    </BuildFrame>
  );
}

const STATE_ICONS: Partial<Record<ReturnType<typeof standing>, ReactNode>> = {
  running: <Spinner aria-hidden size="sm" />,
  met: <CheckIcon aria-hidden className="size-4 text-success" />,
  limited: <CircleAlertIcon aria-hidden className="size-4 text-warning" />,
  failed: <CircleAlertIcon aria-hidden className="size-4 text-destructive-foreground" />,
};

/** How far a run is, and why it ended if that was early. */
function Standing({
  run,
  words,
  slowed,
}: {
  readonly run: SwarmRun;
  readonly words: RunWords;
  /** Why fewer agents work than could. */
  readonly slowed: Readonly<Record<string, string>>;
}) {
  const { swarm } = useInlineCardCopy();
  const state = standing(run);
  const phases: Readonly<Record<string, string>> = { ...swarm.phases, ...words.phases };
  const word =
    state === "running" ? (phases[run.phase ?? ""] ?? swarm.phases.starting) : swarm.states[state];
  const why =
    state === "running" ? slowed[run.phase === "waiting" ? "waiting" : (run.held ?? "")] : null;
  const reset = run.resetsAt === null ? null : new Date(run.resetsAt);
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <p role="status" data-swarm-state={state} className="flex min-w-0 items-center gap-2 text-sm">
        <span className="flex min-w-0 items-center gap-1.5 text-foreground">
          {STATE_ICONS[state]}
          {word}
        </span>
        {run.total > 0 ? (
          <span className="text-muted-foreground tabular-nums">
            {words.progress(run.done, run.total)}
          </span>
        ) : null}
      </p>
      {run.status === "running" && run.total > 0 ? (
        <div
          role="progressbar"
          aria-label={word}
          aria-valuemin={0}
          aria-valuemax={run.total}
          aria-valuenow={run.done}
          className="h-1 overflow-hidden rounded-full bg-muted"
        >
          <div
            className="h-full rounded-full bg-foreground/60 transition-[width] motion-reduce:transition-none"
            style={{ width: `${(100 * run.done) / run.total}%` }}
          />
        </div>
      ) : null}
      {why ? <p className="text-sm break-keep text-muted-foreground">{why}</p> : null}
      {run.error ? (
        <p className="text-sm break-keep wrap-anywhere text-muted-foreground">
          {run.error}
          {reset && !Number.isNaN(reset.getTime()) ? ` · ${swarm.resets(reset)}` : null}
        </p>
      ) : null}
    </div>
  );
}

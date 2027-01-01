import { ThreadId, type EnvironmentId } from "@nabla-engine/contracts";
import { CalendarClockIcon, CheckIcon, ChevronDownIcon, CircleAlertIcon } from "lucide-react";
import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";

import { Button } from "../../components/ui/button";
import { MenuRadioGroup, MenuRadioItem } from "../../components/ui/menu";
import { Skeleton } from "../../components/ui/skeleton";
import { Spinner } from "../../components/ui/spinner";
import { cn } from "../../lib/utils";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { AgentFace } from "../AgentFace";
import { Control } from "../builder/parts";
import { useHostSource } from "../builder/useHostSource";
import { CardFoot } from "../inlineCard/CardFoot";
import { CardName, type InlineCardText } from "../inlineCard/CardName";
import { CardPlace } from "../inlineCard/CardPlace";
import { reviewText } from "../inlineCard/inlineCard.logic";
import { type InlineCardCopy, useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { type NablaComputer, useNablaComputer } from "../nablaComputers";
import { openInNabla } from "../nablaOpen";
import { NablaWorkRow } from "../NablaWorkLine";
import { readNablaHost, type NablaRoutines, type NablaSetupSource } from "../native/host";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import {
  readNablaRoutine,
  readRoutineSetup,
  visibleSetupFields,
  type PendingSetup,
  type SetupOption,
  type RoutineCardRef,
  type NablaRoutineNow,
} from "./routineCard.logic";

const nothing = () => undefined;
const never = () => nothing;

// A single card can gain siblings before its request settles. Keep the new controls locked too.
interface DecisionObserver {
  readonly onDecision?: ((choice: "approve" | "decline" | null) => void) | undefined;
}

/**
 * A Routine an agent saved from this chat (contract 4.10): who does what and when, and the one step
 * only the person takes, `Turn on`. It follows the Routine, so it stays true after a change
 * elsewhere in Nabla. A chat on another of the person's computers saved it there (Nabla D886). Where
 * that Nabla has no such Routine, a quiet line says that one was saved.
 */
export function RoutineCard(
  props: RoutineCardRef &
    DecisionObserver & {
      readonly environmentId: EnvironmentId;
      readonly onOpenThread: (threadId: ThreadId) => void;
    },
) {
  const { routineId } = props;
  const { routine: copy, hidden } = useInlineCardCopy();
  const host = readNablaHost();
  // Another computer's Routine may have the id of one here.
  const here = usePrimaryEnvironmentId() === props.environmentId;
  const computer = useNablaComputer(here ? null : props.environmentId);
  const routines =
    (here ? host?.routines : computer && host?.routinesFor?.(props.environmentId)) ?? null;
  const { request } = props;
  const setup = request ? routines?.setup?.(request.id, routineId, request.threadId) : undefined;
  const display = useHostSource(setup);
  const trouble = useSyncExternalStore(setup?.subscribe ?? never, () => setup?.trouble?.() ?? null);
  const review = readRoutineSetup(display, copy.setup.fields, hidden);
  const revision = review?.state === "pending" ? review.revision : null;
  // A failed read takes the review off the card. What the person saw of this request outlives it.
  const [seen, setSeen] = useState({ id: request?.id, revision });
  if (revision !== null && (seen.revision === null || seen.id !== request?.id))
    setSeen({ id: request?.id, revision });
  if (request && review?.state !== "applied") {
    const local = computer ? copy.setup.away(computer.name) : copy.setup.local;
    if (!setup) return <Quiet label={local} />;
    if (display === undefined) return <Skeleton className="h-32 w-full" />;
    if (!review || review.state === "failed") {
      return (
        <NablaErrorState
          title={copy.setup.failed}
          detail={review?.state === "failed" ? (trouble ?? "") : ""}
          onRetry={setup.retry}
        />
      );
    }
    if (review.state === "local") return <Quiet label={local} />;
    if (review.state !== "pending") return <Quiet label={copy.setup[review.state]} />;
    return (
      <SetupReview
        key={request.id}
        routineId={routineId}
        review={review}
        display={display}
        source={setup}
        computer={computer}
        acknowledged={seen.revision}
        onAcknowledge={() => setSeen({ id: request.id, revision: review.revision })}
        onDecision={props.onDecision}
      />
    );
  }
  return (
    <SavedRoutine
      routineId={routineId}
      routines={routines}
      computer={computer}
      onOpenThread={props.onOpenThread}
      onDecision={props.onDecision}
    />
  );
}

export function Quiet({ label }: { readonly label: string }) {
  return <NablaWorkRow icon={<CalendarClockIcon className="size-4" />} label={label} wrapLabel />;
}

function SavedRoutine(
  props: DecisionObserver & {
    readonly routineId: string;
    readonly routines: NablaRoutines | null;
    readonly computer: NablaComputer | null;
    readonly onOpenThread: (threadId: ThreadId) => void;
  },
) {
  const { routineId, routines } = props;
  const { routine: copy, hidden } = useInlineCardCopy();
  const source = routines?.follow(routineId);
  const subscribe = source?.subscribe ?? never;
  const routine = readNablaRoutine(
    useSyncExternalStore(subscribe, source?.current ?? nothing),
    hidden,
  );
  const trouble = useSyncExternalStore(subscribe, () => routines?.trouble?.(routineId) ?? null);
  if (routines === null || routine === null) {
    return (
      <NablaWorkRow
        icon={<CalendarClockIcon className="size-4" />}
        label={trouble === null ? copy.saved : `${copy.saved} · ${trouble}`}
      />
    );
  }
  return <Card {...props} routine={routine} routines={routines} />;
}

type Doing = "turnOn" | "run";

const Said = (props: { readonly children: ReactNode }) => (
  <span
    role="status"
    className="flex items-center gap-1.5 px-2 whitespace-nowrap text-muted-foreground"
  >
    {props.children}
  </span>
);

export function OpenRoutine({
  routineId,
  name,
}: {
  readonly routineId: string;
  readonly name: string;
}) {
  const copy = useInlineCardCopy().routine;
  return (
    <Button
      variant="ghost"
      aria-label={copy.of(copy.open, name)}
      onClick={() => openInNabla({ place: "routines", routineId })}
    >
      {copy.open}
    </Button>
  );
}

function Card(
  props: DecisionObserver & {
    readonly routineId: string;
    readonly routine: NablaRoutineNow;
    readonly routines: NablaRoutines;
    /** The person's other computer it is on. Null for this one. */
    readonly computer: NablaComputer | null;
    readonly onOpenThread: (threadId: ThreadId) => void;
  },
) {
  const { computer, routine, routines, routineId } = props;
  const { name, on, running, next, threadId, turnedOff } = routine;
  const { routine: copy, runsOn } = useInlineCardCopy();
  const [doing, setDoing] = useState<Doing | null>(null);
  const [problem, setProblem] = useState("");
  const act = async (what: Doing) => {
    if (what === "turnOn") props.onDecision?.("approve");
    setDoing(what);
    setProblem("");
    try {
      await routines[what](routineId);
    } catch (error) {
      setProblem(error instanceof Error && error.message !== "" ? error.message : copy.failed);
    }
    setDoing(null);
    if (what === "turnOn") props.onDecision?.(null);
  };
  if (turnedOff?.reason) {
    return (
      <RoutineFrame routineId={routineId} status="off" routine={routine} away={computer !== null}>
        {turnedOff.changed && (
          <div className="px-5 pb-2">
            <Problem line={copy.setup.changed} flush />
          </div>
        )}
        <CardFoot
          answers={
            computer === null ? (
              <OpenRoutine routineId={routineId} name={name} />
            ) : (
              <CardPlace>{runsOn(computer.name)}</CardPlace>
            )
          }
        >
          <p className="px-2 text-xs wrap-anywhere">
            {copy.stopped(turnedOff.by, turnedOff.reason)}
          </p>
        </CardFoot>
      </RoutineFrame>
    );
  }
  const working = doing === null ? (running ? copy.running : null) : copy.doing[doing];
  // Beside `Turn on` stands what it allows; once on, when it starts next.
  const beside = on ? next && copy.next(next) : routine.permission;
  return (
    <RoutineFrame
      routineId={routineId}
      status={running ? "running" : on ? "on" : "off"}
      routine={routine}
      away={computer !== null}
    >
      <CardFoot
        answers={
          <>
            {working === null ? null : (
              <Said>
                <Spinner aria-hidden size="sm" />
                {working}
              </Said>
            )}
            <NablaApprovalActions
              approve={
                on
                  ? undefined
                  : {
                      label: copy.turnOn,
                      name: copy.of(copy.turnOn, name),
                      disabled: doing !== null,
                      onClick: () => void act("turnOn"),
                    }
              }
            >
              {threadId !== null ? (
                <Button variant="ghost" onClick={() => props.onOpenThread(ThreadId.make(threadId))}>
                  {copy.openChat}
                </Button>
              ) : computer === null ? (
                // Nabla opens only this computer's Routines.
                <OpenRoutine routineId={routineId} name={name} />
              ) : null}
              {running ? null : (
                <Button
                  variant="ghost"
                  aria-label={copy.of(copy.run, name)}
                  disabled={doing !== null}
                  onClick={() => void act("run")}
                >
                  {copy.run}
                </Button>
              )}
            </NablaApprovalActions>
            {/* Where `Turn on` stood, so that a second click on it starts nothing. */}
            {on ? (
              <Said>
                <CheckIcon aria-hidden className="size-4 text-success" />
                {copy.on}
              </Said>
            ) : null}
          </>
        }
      >
        {computer ? <CardPlace className="px-2">{runsOn(computer.name)}</CardPlace> : null}
        {turnedOff ? (
          <p className="px-2 text-xs wrap-anywhere">{copy.edited(turnedOff.by)}</p>
        ) : null}
        {problem ? (
          <Problem line={problem} />
        ) : beside ? (
          <p className="px-2 text-xs text-muted-foreground">{beside}</p>
        ) : null}
      </CardFoot>
    </RoutineFrame>
  );
}

export function RoutineFace({
  owner,
  away,
  size,
}: {
  readonly owner: NablaRoutineNow["owner"];
  readonly away: boolean;
  readonly size: number;
}) {
  return (
    <AgentFace
      agent={{
        kind: owner.kind,
        agentId: owner.id,
        teamId: owner.id,
        name: owner.name,
        driverKind: owner.driverKind,
        away,
      }}
      size={size}
      harness={false}
    />
  );
}

function RoutineFrame(props: {
  readonly routineId: string;
  readonly routine: NablaRoutineNow;
  readonly status: "off" | "on" | "running" | "pending";
  readonly away: boolean;
  readonly details?: ReadonlyArray<InlineCardText>;
  readonly children: ReactNode;
}) {
  const { routine } = props;
  const { name, owner } = routine;
  return (
    <div
      data-nabla-routine-card={props.routineId}
      data-status={props.status}
      role="group"
      aria-label={name}
      className="@container flex min-w-0 flex-col rounded-lg border border-border bg-card text-sm text-foreground"
    >
      <div className="flex min-w-0 items-center gap-4 px-5 pt-5 pb-3">
        <RoutineFace owner={owner} away={props.away} size={40} />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          {routine.turnedOff?.reason && !routine.turnedOff.changed ? (
            <p className="text-base font-medium wrap-anywhere">{name}</p>
          ) : (
            <>
              <CardName
                title={name}
                target={name}
                details={props.details ?? routine.facts}
                size="head"
              />
              <p className="text-xs wrap-anywhere text-muted-foreground">{routine.when}</p>
              {props.status !== "pending" && <RoutineDecision routine={routine} />}
              <RoutineTask task={routine.task} />
              {routine.turnedOff?.changed && (
                <p className="text-xs wrap-anywhere text-muted-foreground">{routine.permission}</p>
              )}
            </>
          )}
        </div>
      </div>
      {props.children}
    </div>
  );
}

export function RoutineDecision({ routine }: { readonly routine: NablaRoutineNow }) {
  const labels = useInlineCardCopy().routine.setup.fields;
  if (!routine.condition) return null;
  return (
    <span className="grid grid-cols-[auto_1fr] gap-x-3 text-xs wrap-anywhere">
      <span className="text-muted-foreground">{labels.condition}</span>
      <span>{routine.condition}</span>
      {routine.sends && (
        <>
          <span className="text-muted-foreground">{labels.sends}</span>
          <span>{routine.sends}</span>
        </>
      )}
    </span>
  );
}

export function RoutineTask({ task }: { readonly task: string }) {
  return task ? (
    <span className="line-clamp-2 text-xs break-keep wrap-anywhere text-muted-foreground">
      {task}
    </span>
  ) : null;
}

export function Problem({
  line,
  flush = false,
}: {
  readonly line: string;
  readonly flush?: boolean;
}) {
  return (
    <p
      className={cn(
        "flex min-w-0 items-start gap-1.5 text-xs text-muted-foreground",
        !flush && "px-2",
      )}
    >
      <CircleAlertIcon
        aria-hidden
        className="mt-0.5 size-3.5 shrink-0 text-destructive-foreground"
      />
      <span role="alert" className="min-w-0 wrap-anywhere">
        {line}
      </span>
    </p>
  );
}

type PickValue = (value: SetupOption["value"]) => void;

// Several rows can be previewing at once. Only the most recent pick on each can clear its hold.
export function useSetupChoices() {
  const copy = useInlineCardCopy();
  const [edits, setEdits] = useState(() => new Map<NablaSetupSource, Promise<void> | string>());
  const pick =
    (source: NablaSetupSource): PickValue =>
    (value) => {
      if (!source.choose) return;
      const pending = source.choose(
        typeof value === "number" ? { runtime_seconds: value } : { permission: value },
      );
      setEdits((current) => new Map(current).set(source, pending));
      const finish = (error?: string) =>
        setEdits((current) => {
          if (current.get(source) !== pending) return current;
          const next = new Map(current);
          if (error) next.set(source, error);
          else next.delete(source);
          return next;
        });
      void pending.then(
        () => finish(),
        (cause) =>
          finish(
            cause instanceof Error && cause.message
              ? reviewText(cause.message, copy.hidden)
              : copy.routine.failed,
          ),
      );
    };
  return {
    pick,
    waiting: (source: NablaSetupSource) =>
      edits.has(source) && typeof edits.get(source) !== "string",
    error: (source: NablaSetupSource) => {
      const value = edits.get(source);
      return typeof value === "string" ? value : null;
    },
  };
}

export function setupControl(
  name: string,
  label: ReactNode,
  options: readonly SetupOption[],
  pick: PickValue | undefined,
  selected?: SetupOption["value"],
  raised = false,
) {
  return (
    <Control
      name={name}
      label={
        <>
          {raised ? (
            <strong className="inline-flex items-center gap-1 font-semibold text-foreground">
              {label}
            </strong>
          ) : (
            label
          )}
          {pick && <ChevronDownIcon aria-hidden className="ml-1 size-3.5 shrink-0" />}
        </>
      }
      menu={
        pick && (
          <MenuRadioGroup value={selected ?? null} onValueChange={pick}>
            {options.map(({ value, label }) => (
              <MenuRadioItem key={value} value={value} closeOnClick>
                {label}
              </MenuRadioItem>
            ))}
          </MenuRadioGroup>
        )
      }
    />
  );
}

function SetupReview(
  props: DecisionObserver & {
    readonly routineId: string;
    readonly review: PendingSetup;
    readonly display: unknown;
    readonly source: NablaSetupSource;
    /** The person's other computer it runs on. Null for this one. */
    readonly computer: NablaComputer | null;
    readonly acknowledged: number | null;
    readonly onAcknowledge: () => void;
  },
) {
  const { computer, review, display, source } = props;
  const { routine, revision } = review;
  const changed = props.acknowledged !== revision;
  const paused = useReviewPause(revision, changed);
  const choices = useSetupChoices();
  const waiting = choices.waiting(source);
  const refusal = choices.error(source);
  const { routine: copy, hidden, runsOn } = useInlineCardCopy();
  const words = copy.setup;
  const [doing, setDoing] = useState<"approve" | "decline" | null>(null);
  const [error, setError] = useState("");
  const decide = async (choice: "approve" | "decline") => {
    props.onAcknowledge();
    props.onDecision?.(choice);
    setDoing(choice);
    setError("");
    try {
      await source.decide(display, choice);
    } catch (cause) {
      setError(
        cause instanceof Error && "changed" in cause && cause.changed === true
          ? words.changed
          : cause instanceof Error && cause.message
            ? cause.message
            : copy.failed,
      );
    }
    setDoing(null);
    props.onDecision?.(null);
  };
  const approve = review.turnsOn ? words.approveOn : words.approve;
  const problem = review.redacted ? words.redacted : review.problem || reviewText(error, hidden);
  return (
    <RoutineFrame
      routineId={props.routineId}
      status="pending"
      routine={routine}
      details={setupDetails(review, words)}
      away={computer !== null}
    >
      <SetupFields
        review={review}
        pick={
          source.choose && !doing && !review.redacted && !review.problem
            ? choices.pick(source)
            : undefined
        }
      />
      <CardFoot
        answers={
          <NablaApprovalActions
            approve={{
              label: doing === "approve" ? words.approving : approve,
              name: copy.of(approve, routine.name),
              disabled:
                doing !== null || waiting || paused || review.redacted || review.problem !== null,
              onClick: () => void decide("approve"),
            }}
            reject={{
              label: doing === "decline" ? words.declining : words.decline,
              name: copy.of(words.decline, routine.name),
              disabled: doing !== null || waiting,
              onClick: () => void decide("decline"),
            }}
          />
        }
      >
        {computer ? <CardPlace className="px-2">{runsOn(computer.name)}</CardPlace> : null}
        {refusal && <Problem line={refusal} />}
        {changed ? <Problem line={words.changed} /> : null}
        {problem && !(changed && problem === words.changed) ? <Problem line={problem} /> : null}
      </CardFoot>
    </RoutineFrame>
  );
}

export function setupDetails(review: PendingSetup, words: InlineCardCopy["routine"]["setup"]) {
  return review.fields
    .filter(({ key, before, after }) => key !== "name" || (before && before !== after))
    .map(({ key, before, after }) => ({
      title: words.fields[key],
      text:
        !review.create && before !== after
          ? [
              `${words.before} · ${before ?? words.none}`,
              `${words.after} · ${after ?? words.removed}`,
            ]
          : (after ?? words.removed),
    }));
}

export function SetupFields({
  review,
  grouped = false,
  marked = false,
  pick,
}: {
  readonly review: PendingSetup;
  readonly grouped?: boolean;
  /** The row above marks what its own choices raise. */
  readonly marked?: boolean;
  readonly pick?: PickValue | undefined;
}) {
  const words = useInlineCardCopy().routine.setup;
  const fields = visibleSetupFields(review, !!pick).filter((field) => {
    const { key, raised, before, after } = field;
    if (!grouped || (!review.create && before !== after)) return true;
    if (key === "permission" || key === "time_limit")
      return raised && !(marked && review.choices?.[key]);
    return raised || key !== "schedule";
  });
  return (
    <>
      {fields.length > 0 && (
        <dl className={cn("grid min-w-0 gap-2 text-xs", !grouped && "px-5 pt-1 pb-3")}>
          {fields.map(({ key, before, after, raised }) => {
            const choice =
              pick && (key === "permission" || key === "time_limit") ? review.choices?.[key] : null;
            return (
              <div
                key={key}
                className={cn(
                  "grid min-w-0 grid-cols-[minmax(5rem,24%)_minmax(0,1fr)] gap-x-3",
                  choice ? "items-center" : "items-start",
                )}
              >
                <dt className="flex items-center gap-1 break-keep wrap-anywhere text-muted-foreground">
                  {raised ? (
                    <CircleAlertIcon
                      aria-label={words.raised}
                      className="size-3.5 shrink-0 text-foreground"
                    />
                  ) : null}
                  {words.fields[key]}
                </dt>
                <dd
                  className={cn(
                    "flex min-w-0 flex-wrap gap-x-2 gap-y-1 wrap-anywhere",
                    choice ? "items-center" : "items-start",
                    key === "task" || key === "description"
                      ? "[&>span]:line-clamp-2"
                      : "whitespace-pre-wrap",
                  )}
                >
                  {!review.create && before !== after ? (
                    <>
                      <span className="min-w-0 text-muted-foreground">{before ?? words.none}</span>
                      <span aria-hidden className="text-muted-foreground">
                        →
                      </span>
                    </>
                  ) : null}
                  {choice && after ? (
                    <span className="-ml-2 inline-flex min-w-0">
                      {setupControl(
                        `${words.fields[key]}: ${after}`,
                        after,
                        choice.options,
                        pick,
                        choice.value,
                        raised,
                      )}
                    </span>
                  ) : (
                    <span className="min-w-0">
                      {raised ? (
                        <strong className="font-semibold">{after ?? words.removed}</strong>
                      ) : (
                        (after ?? words.removed)
                      )}
                    </span>
                  )}
                </dd>
              </div>
            );
          })}
        </dl>
      )}
      {review.warnings.length > 0 ? (
        <ul className={cn("grid min-w-0 gap-1.5 text-xs", !grouped && "px-5 pb-3")}>
          {review.warnings.map((line, index) => (
            <li
              key={line + review.warnings.slice(0, index).filter((value) => value === line).length}
              className="flex min-w-0 items-start gap-1.5 wrap-anywhere"
            >
              <CircleAlertIcon aria-hidden className="mt-0.5 size-3.5 shrink-0" />
              {line}
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}

// Restart the full delay even for a quick add then remove, or a reversion to an earlier value.
export function useReviewPause(value: string | number, changed = false) {
  const [gate, setGate] = useState({ value, paused: changed });
  if (gate.value !== value) setGate({ value, paused: true });
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- Cancel the review timer on every change or unmount.
  useEffect(() => {
    if (!gate.paused) return;
    const timer = window.setTimeout(() => setGate({ value: gate.value, paused: false }), 2000);
    return () => window.clearTimeout(timer);
  }, [gate]);
  return gate.paused;
}

import type { EnvironmentId, ThreadId } from "@nabla-engine/contracts";
import { CircleAlertIcon } from "lucide-react";
import { useRef, useState, useSyncExternalStore } from "react";

import { Skeleton } from "../../components/ui/skeleton";
import { cn } from "../../lib/utils";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { toggled } from "../builder/buildCard.logic";
import { PickRow } from "../builder/parts";
import { useHostSource } from "../builder/useHostSource";
import { CardFoot } from "../inlineCard/CardFoot";
import { CardName } from "../inlineCard/CardName";
import { CardPlace } from "../inlineCard/CardPlace";
import { reviewText } from "../inlineCard/inlineCard.logic";
import { type InlineCardCopy, useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { useNablaComputer } from "../nablaComputers";
import { readNablaHost, type NablaRoutines } from "../native/host";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import {
  OpenRoutine,
  Problem,
  Quiet,
  RoutineCard,
  RoutineDecision,
  RoutineFace,
  RoutineTask,
  SetupFields,
  setupControl,
  setupDetails,
  useSetupChoices,
  useReviewPause,
} from "./RoutineCard";
import {
  raisedAlone,
  readNablaRoutine,
  readRoutineSetup,
  type RoutineCardRow,
  type NablaRoutineNow,
  type PendingSetup,
  type SetupKey,
} from "./routineCard.logic";

const CHOICE_KEYS = ["permission", "time_limit"] as const;
// `Set for all` and the rows share these columns where a name still fits beside them.
const CHOICE_COLUMNS = "@xl:grid @xl:grid-cols-[8.5rem_8rem]";
// Where a `PickRow` starts, and where its name does: past the checkbox and the face.
const ROW_EDGE = "min-w-0 px-2";
const NAME_EDGE = "pr-2 pl-20.5 sm:pl-20";

// What the person left out of each card. Leaving the chat unmounts it, and the card that comes
// back must not offer to turn on more than they left.
const leftOut = new Map<string, ReadonlySet<string>>();

type Choice = "approve" | "decline";
type Failure = { readonly choice: Choice; readonly message: string };
const rowKey = ({ routineId, request }: RoutineCardRow) =>
  JSON.stringify([routineId, request?.id, request?.threadId]);

// Activity can change independently of what turning this saved routine on would allow.
function savedVersion({ name, owner, when, permission, task, facts, turnedOff }: NablaRoutineNow) {
  return JSON.stringify([name, owner, when, permission, task, facts, turnedOff]);
}

// A single subscription snapshot makes the footer decide exactly the rows painted above it.
// The host owns each display object and pairs it with its own mark.
function watchRows(
  rows: readonly RoutineCardRow[],
  routines: NablaRoutines | null,
  copy: InlineCardCopy,
) {
  const readers = rows.map((ref) => {
    const { routineId, request } = ref;
    const setup = request ? routines?.setup?.(request.id, routineId, request.threadId) : undefined;
    const saved = request ? undefined : routines?.follow(routineId);
    const source = setup ?? saved;
    const key = rowKey(ref);
    const line = (display: unknown, trouble: string | null | undefined) => {
      const review = setup
        ? readRoutineSetup(display, copy.routine.setup.fields, copy.hidden)
        : null;
      const pending = review?.state === "pending" ? review : null;
      const routine = saved ? readNablaRoutine(display, copy.hidden) : (pending?.routine ?? null);
      const problem = pending?.redacted ? copy.routine.setup.redacted : pending?.problem;
      const eligible = pending ? !problem : !!routine && !routine.on && !routine.turnedOff?.reason;
      const decide = async (choice: Choice) => {
        if (pending && setup && (choice === "decline" || eligible)) {
          await setup.decide(display, choice);
        } else if (choice === "approve" && eligible && saved && routines) {
          // turnOn reads the current consent synchronously. Never substitute a newer one
          // while this row was waiting behind a slower request.
          if (saved.current() !== display)
            throw Object.assign(new Error(copy.routine.setup.changed), { changed: true });
          await routines.turnOn(routineId);
        }
      };
      return {
        key,
        ref,
        setup,
        display,
        trouble,
        review,
        pending,
        routine,
        problem,
        eligible,
        decide,
        version: pending ? pending.revision : eligible && routine ? savedVersion(routine) : null,
      };
    };
    let last: ReturnType<typeof line> | undefined;
    const read = () => {
      const display = source?.current();
      const trouble = saved ? routines?.trouble?.(routineId) : (setup?.trouble?.() ?? null);
      if (!last || last.display !== display || last.trouble !== trouble)
        last = line(display, trouble);
      return last;
    };
    return { source, read };
  });
  let current: ReturnType<(typeof readers)[number]["read"]>[] = [];
  return {
    rows,
    routines,
    copy,
    current: () => {
      const next = readers.map(({ read }) => read());
      if (next.some((line, i) => line !== current[i])) current = next;
      return current;
    },
    subscribe: (notify: () => void) => {
      const stops = readers.map(({ source }) => source?.subscribe(notify));
      return () => {
        for (const stop of stops) stop?.();
      };
    },
  };
}
type Line = ReturnType<ReturnType<typeof watchRows>["current"]>[number];

export function RoutineCards(props: {
  /** One per answer in its environment. */
  readonly cardId: string;
  readonly rows: readonly RoutineCardRow[];
  readonly environmentId: EnvironmentId;
  readonly onOpenThread: (threadId: ThreadId) => void;
}) {
  const { cardId, rows, environmentId, onOpenThread } = props;
  const paused = useReviewPause(JSON.stringify(rows.map(rowKey)));
  const [busy, setBusy] = useState<Choice | null>(null);
  if (rows.length === 1) {
    return (
      <fieldset className="min-w-0" disabled={paused || busy !== null}>
        <RoutineCard
          {...rows[0]!}
          environmentId={environmentId}
          onOpenThread={onOpenThread}
          onDecision={setBusy}
        />
      </fieldset>
    );
  }
  return (
    <RoutineGroup
      cardId={cardId}
      rows={rows}
      environmentId={environmentId}
      paused={paused}
      busy={busy}
      setBusy={setBusy}
    />
  );
}

function useChanges(lines: readonly Line[]) {
  const [seen, setSeen] = useState({
    lines,
    sequence: 0,
    changed: new Set<string>(),
    versions: new Map<string, NonNullable<Line["version"]>>(),
  });
  if (lines !== seen.lines) {
    const previous = new Map(seen.lines.map((line) => [line.key, line.version]));
    // A row has no version while its read fails. Compare with the last one the person saw.
    const versions = new Map(seen.versions);
    for (const [key, version] of previous) if (version !== null) versions.set(key, version);
    const changed = new Set(seen.changed);
    let pause = false;
    for (const { key, version } of lines) {
      if (version === null || !previous.has(key) || version === previous.get(key)) continue;
      if (versions.has(key) && versions.get(key) !== version) changed.add(key);
      pause = true;
    }
    setSeen({ lines, sequence: seen.sequence + Number(pause), changed, versions });
  }
  const paused = useReviewPause(seen.sequence);
  const acknowledge = (pressed: readonly Line[]) =>
    setSeen((current) => {
      const changed = new Set(current.changed);
      for (const { key } of pressed) changed.delete(key);
      return { ...current, changed };
    });
  return { paused, changed: seen.changed, acknowledge };
}

function RoutineGroup({
  cardId,
  rows,
  environmentId,
  paused,
  busy,
  setBusy,
}: {
  readonly cardId: string;
  readonly rows: readonly RoutineCardRow[];
  readonly environmentId: EnvironmentId;
  readonly paused: boolean;
  readonly busy: Choice | null;
  readonly setBusy: (choice: Choice | null) => void;
}) {
  const here = usePrimaryEnvironmentId() === environmentId;
  const computer = useNablaComputer(here ? null : environmentId);
  const host = readNablaHost();
  const routines = (here ? host?.routines : computer && host?.routinesFor?.(environmentId)) ?? null;
  const copy = useInlineCardCopy();
  const words = copy.routine;
  const [store, setStore] = useState(() => watchRows(rows, routines, copy));
  if (store.rows !== rows || store.routines !== routines || store.copy !== copy) {
    setStore(watchRows(rows, routines, copy));
  }
  const lines = useSyncExternalStore(store.subscribe, store.current);
  const changes = useChanges(lines);
  const card = `${environmentId}:${cardId}`;
  const [excluded, setExcluded] = useState<ReadonlySet<string>>(
    () => leftOut.get(card) ?? new Set(),
  );
  const toggle = (routineId: string) => {
    const next = toggled(excluded, routineId);
    leftOut.set(card, next);
    setExcluded(next);
  };
  const [failures, setFailures] = useState(() => new Map<string, Failure>());
  const sending = useRef(false);
  const canPick = (line: Line) => line.eligible && !failures.has(line.key);
  // By routine, not by row: one the person left out stays out when the agent asks for it again.
  const picked = lines.filter((line) => canPick(line) && !excluded.has(line.ref.routineId));
  const requests = lines.filter((line) => line.pending);
  const choices = useSetupChoices();
  const editable = lines.filter(
    ({ pending, eligible, setup }) => eligible && pending?.choices && setup?.choose,
  );
  const waiting = editable.some(({ setup }) => setup && choices.waiting(setup));
  const lock = busy !== null || paused || waiting;
  const forAll = (key: SetupKey) => {
    const targets = editable.flatMap(({ setup, pending }) => {
      const field = pending?.choices?.[key];
      return setup && field ? [{ setup, field }] : [];
    });
    const options = new Map(
      targets.flatMap(({ field }) => field.options.map((opt) => [opt.value, opt] as const)),
    );
    if (!options.size) return null;
    const label = words.setup.fields[key];
    return (
      <span key={key}>
        {setupControl(
          `${words.setForAll} ${label}`,
          label,
          [...options.values()],
          busy
            ? undefined
            : (value) => {
                for (const { setup, field } of targets) {
                  if (field.options.some((o) => o.value === value)) choices.pick(setup)(value);
                }
              },
        )}
      </span>
    );
  };
  const approveLocked = lock || changes.paused;
  const submit = async (pressed: readonly Line[], choice: Choice) => {
    if (sending.current || lock || (choice === "approve" && changes.paused)) return;
    sending.current = true;
    setBusy(choice);
    changes.acknowledge(pressed);
    for (const line of pressed) {
      try {
        await line.decide(choice);
        setFailures((current) => {
          if (!current.has(line.key)) return current;
          const next = new Map(current);
          next.delete(line.key);
          return next;
        });
      } catch (cause) {
        const message =
          cause instanceof Error && "changed" in cause && cause.changed === true
            ? words.setup.changed
            : cause instanceof Error && cause.message
              ? reviewText(cause.message, copy.hidden)
              : words.failed;
        setFailures((current) => new Map(current).set(line.key, { choice, message }));
      }
    }
    sending.current = false;
    setBusy(null);
  };
  const title = lines.every(({ pending, ref }) => pending?.create ?? ref.create)
    ? words.newRoutines
    : words.changes;
  const turnsOn = picked.every((line) => line.pending?.turnsOn ?? true);
  const showApprove = lines.some(canPick);
  return (
    <fieldset
      disabled={busy !== null}
      data-nabla-routine-card={rows[0]?.routineId}
      role="group"
      aria-label={title}
      className="@container min-w-0 rounded-lg border border-border bg-card text-sm text-foreground"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 pt-4 pb-1">
        <h3 className="font-medium">{title}</h3>
        {editable.length >= 2 && (
          <div
            role="group"
            aria-label={words.setForAll}
            className="flex min-w-0 flex-wrap items-center gap-x-1 text-xs"
          >
            <span className="mr-1">{words.setForAll}</span>
            <span className={cn("inline-flex flex-wrap items-center", CHOICE_COLUMNS)}>
              {CHOICE_KEYS.map(forAll)}
            </span>
          </div>
        )}
        {computer && <CardPlace>{copy.runsOn(computer.name)}</CardPlace>}
      </div>
      <ul className="min-w-0 divide-y divide-border px-3 pb-2">
        {lines.map((line) => {
          const { key, pending, ref, setup, review } = line;
          const failure = failures.get(key);
          const refusal = pending && setup && choices.error(setup);
          const local = computer ? words.setup.away(computer.name) : words.setup.local;
          const retry =
            failure &&
            (failure.choice === "approve" ? line.eligible && !approveLocked : pending && !lock);
          return (
            <li key={key} className="min-w-0 py-2">
              {ref.request && (!setup || review?.state === "local") ? (
                <div className={ROW_EDGE}>
                  <Quiet label={local} />
                </div>
              ) : ref.request && line.display === undefined ? (
                <div className={ROW_EDGE}>
                  <Skeleton className="h-12 w-full" />
                </div>
              ) : ref.request && (!review || review.state === "failed") ? (
                <div className={ROW_EDGE}>
                  <NablaErrorState
                    title={words.setup.failed}
                    detail={review?.state === "failed" ? (line.trouble ?? "") : ""}
                    onRetry={busy ? undefined : setup?.retry}
                  />
                </div>
              ) : (
                <RoutineLine
                  line={line}
                  routines={routines}
                  away={!here}
                  picked={picked.includes(line)}
                  pick={!busy && setup && editable.includes(line) ? choices.pick(setup) : undefined}
                  mixed={!turnsOn}
                  onPick={canPick(line) && !busy ? () => toggle(ref.routineId) : undefined}
                />
              )}
              <div className={cn("grid min-w-0 gap-1.5 pb-1 empty:hidden", NAME_EDGE)}>
                {pending && (
                  <SetupFields review={pending} grouped marked={editable.includes(line)} />
                )}
                {refusal && <Problem line={refusal} flush />}
                {line.problem && <Problem line={line.problem} flush />}
                {line.version !== null &&
                  changes.changed.has(key) &&
                  failure?.message !== words.setup.changed && (
                    <Problem line={words.setup.changed} flush />
                  )}
                {failure?.choice === "approve" && line.eligible && (pending?.turnsOn ?? true) && (
                  <span className="text-xs text-muted-foreground">{words.turnsOn}</span>
                )}
                {line.version !== null && failure && (
                  <NablaErrorState
                    title={failure.message}
                    action={
                      retry
                        ? { label: copy.retry, onClick: () => void submit([line], failure.choice) }
                        : undefined
                    }
                  />
                )}
              </div>
            </li>
          );
        })}
      </ul>
      {(showApprove || requests.length > 0) && (
        <CardFoot
          answers={
            <NablaApprovalActions
              reject={
                requests.length
                  ? {
                      label: busy === "decline" ? words.setup.declining : words.declineAll,
                      disabled: lock,
                      onClick: () => void submit(requests, "decline"),
                    }
                  : undefined
              }
              approve={
                showApprove
                  ? {
                      label:
                        busy === "approve"
                          ? words.setup.approving
                          : words.approveMany(picked.length, turnsOn),
                      disabled: approveLocked || !picked.length,
                      onClick: () => void submit(picked, "approve"),
                    }
                  : undefined
              }
            />
          }
        />
      )}
    </fieldset>
  );
}

function RoutineLine({
  line,
  routines,
  away,
  picked,
  pick,
  mixed,
  onPick,
}: {
  readonly line: Line;
  readonly routines: NablaRoutines | null;
  readonly away: boolean;
  readonly picked: boolean;
  readonly pick: ((value: string | number) => void) | undefined;
  readonly mixed: boolean;
  readonly onPick: (() => void) | undefined;
}) {
  const { routine: words, hidden } = useInlineCardCopy();
  const { pending, review, ref } = line;
  // Closed requests only carry their state. Keep the last reviewed name, never its action.
  const [last, setLast] = useState<PendingSetup | null>(pending);
  if (pending && pending !== last) setLast(pending);
  const applied = review?.state === "applied";
  const live = readNablaRoutine(
    useHostSource(applied ? routines?.follow(ref.routineId) : undefined),
    hidden,
  );
  const routine = line.routine ?? live ?? last?.routine;
  const details = pending ?? (live ? null : last);
  const showsSwitch =
    pending &&
    !pending.create &&
    pending.fields.some(
      ({ key, before, after }) => key === "enabled" && before === "Off" && after === "On",
    );
  const willTurnOn = mixed && picked && (pending?.turnsOn ?? true) && !showsSwitch;
  const status =
    review && review.state !== "pending" && review.state !== "applied"
      ? words.setup[review.state]
      : routine?.on
        ? words.on
        : applied
          ? words.savedState
          : willTurnOn
            ? words.turnsOn
            : null;
  if (!routine)
    return (
      <div className={ROW_EDGE}>
        <Quiet
          label={status ?? (line.trouble ? `${words.saved} · ${line.trouble}` : words.saved)}
        />
      </div>
    );
  const { name, owner, turnedOff } = routine;
  const reasonOnly = turnedOff?.reason && !turnedOff.changed;
  const after = (field: string) => details?.fields.find(({ key }) => key === field)?.after;
  const time =
    after("time_limit") ?? routine.facts.find(({ title }) => title === "Time limit")?.text;
  const permission = after("permission") ?? routine.permission;
  const facts = [permission, time].filter(Boolean).join(" · ");
  const title = reasonOnly ? (
    <span className="wrap-anywhere">{name}</span>
  ) : (
    <span className="relative z-10 min-w-0 self-start">
      <CardName
        title={name}
        target={name}
        size="line"
        wrap
        details={details ? setupDetails(details, words.setup) : routine.facts}
      />
    </span>
  );
  const controls = pick && pending?.choices && (
    <span
      className={cn(
        "flex min-w-0 flex-wrap items-center text-xs text-muted-foreground @max-md:-ml-2 @max-md:w-full",
        CHOICE_COLUMNS,
      )}
    >
      {CHOICE_KEYS.map((key) => {
        const choice = pending.choices?.[key];
        const label = key === "permission" ? permission : time;
        const raised = pending.fields.some(
          (field) => field.key === key && raisedAlone(pending, field),
        );
        return choice && label ? (
          <span key={key} className="relative z-10 inline-flex min-w-0">
            {setupControl(
              `${name} ${words.setup.fields[key]}: ${label}${raised ? ` · ${words.setup.raised}` : ""}`,
              raised ? (
                <>
                  <CircleAlertIcon aria-hidden className="size-3.5 shrink-0" />
                  {label}
                </>
              ) : (
                label
              ),
              choice.options,
              pick,
              choice.value,
              raised,
            )}
          </span>
        ) : (
          <span className="px-2" key={key}>
            {label}
          </span>
        );
      })}
    </span>
  );
  const summary = (
    <span className="flex flex-col gap-0.5 text-xs wrap-anywhere text-muted-foreground">
      {!reasonOnly && (
        <>
          <span>{after("schedule") ?? routine.when}</span>
          {!pending && <RoutineDecision routine={routine} />}
          <RoutineTask task={routine.task} />
          {!controls && <span className="@md:hidden">{facts}</span>}
        </>
      )}
      {turnedOff && (
        <span>
          {turnedOff.reason
            ? words.stopped(turnedOff.by, turnedOff.reason)
            : words.edited(turnedOff.by)}
        </span>
      )}
    </span>
  );
  const state = status && (
    <span
      role="status"
      className={cn(
        "text-xs wrap-anywhere text-muted-foreground",
        controls ? "@md:text-right" : "max-w-[33%] text-right",
      )}
    >
      {status}
    </span>
  );
  const row = (
    <PickRow
      checkFirst
      name={name}
      picked={picked}
      onPick={onPick}
      icon={<RoutineFace owner={owner} away={away} size={32} />}
      titleContent={
        controls ? (
          <span className="flex min-w-0 flex-1 gap-x-2 gap-y-1 @max-md:flex-col @md:items-center">
            <span className="flex min-w-0 flex-1 flex-col">
              {title}
              {summary}
            </span>
            {/* The status goes under the choices, which keep the columns of `Set for all`. */}
            <span className="flex min-w-0 flex-col gap-y-1 @md:items-end">
              {controls}
              {state}
            </span>
          </span>
        ) : (
          title
        )
      }
      sub={!controls && summary}
    >
      {!controls && !reasonOnly && facts && (
        <span className="max-w-[40%] text-right text-xs wrap-anywhere text-muted-foreground @max-md:hidden">
          {facts}
        </span>
      )}
      {turnedOff?.reason && !away && (
        <span className="relative z-10">
          <OpenRoutine routineId={ref.routineId} name={name} />
        </span>
      )}
      {!controls && state}
    </PickRow>
  );
  return turnedOff?.changed ? (
    <>
      {row}
      <div className={NAME_EDGE}>
        <Problem line={words.setup.changed} flush />
      </div>
    </>
  ) : (
    row
  );
}

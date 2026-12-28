import { ThreadId, type EnvironmentId } from "@nabla-engine/contracts";
import { CalendarClockIcon, CheckIcon, CircleAlertIcon } from "lucide-react";
import { useState, useSyncExternalStore, type ReactNode } from "react";

import { Button } from "../../components/ui/button";
import { Spinner } from "../../components/ui/spinner";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { AgentFace } from "../AgentFace";
import { CardFoot } from "../inlineCard/CardFoot";
import { CardName } from "../inlineCard/CardName";
import { CardPlace } from "../inlineCard/CardPlace";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { type NablaComputer, useNablaComputer } from "../nablaComputers";
import { openInNabla } from "../nablaOpen";
import { NablaWorkRow } from "../NablaWorkLine";
import { readNablaHost, type NablaRoutines } from "../native/host";
import { NablaApprovalActions } from "../ui";
import { readNablaRoutine, type NablaRoutineNow } from "./routineCard.logic";

const nothing = () => undefined;
const never = () => nothing;

/**
 * A Routine an agent saved from this chat (contract 4.10): who does what and when, and the one step
 * only the person takes, `Turn on`. It follows the Routine, so it stays true after a change
 * elsewhere in Nabla. A chat on another of the person's computers saved it there (Nabla D886). Where
 * that Nabla has no such Routine, a quiet line says that one was saved.
 */
export function RoutineCard(props: {
  readonly routineId: string;
  readonly environmentId: EnvironmentId;
  readonly onOpenThread: (threadId: ThreadId) => void;
}) {
  const { routineId } = props;
  const copy = useInlineCardCopy().routine;
  const host = readNablaHost();
  // Another computer's Routine may have the id of one here.
  const here = usePrimaryEnvironmentId() === props.environmentId;
  const computer = useNablaComputer(here ? null : props.environmentId);
  const routines =
    (here ? host?.routines : computer && host?.routinesFor?.(props.environmentId)) ?? null;
  const source = routines?.follow(routineId);
  const subscribe = source?.subscribe ?? never;
  const routine = readNablaRoutine(useSyncExternalStore(subscribe, source?.current ?? nothing));
  const trouble = useSyncExternalStore(subscribe, () => routines?.trouble?.(routineId) ?? null);
  if (routines === null || routine === null) {
    return (
      <NablaWorkRow
        icon={<CalendarClockIcon className="size-4" />}
        label={trouble === null ? copy.saved : `${copy.saved} · ${trouble}`}
      />
    );
  }
  return <Card {...props} routine={routine} routines={routines} computer={computer} />;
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

function Card(props: {
  readonly routineId: string;
  readonly routine: NablaRoutineNow;
  readonly routines: NablaRoutines;
  /** The person's other computer it is on. Null for this one. */
  readonly computer: NablaComputer | null;
  readonly onOpenThread: (threadId: ThreadId) => void;
}) {
  const { computer, routine, routines, routineId } = props;
  const { name, owner, on, running, next, threadId } = routine;
  const { routine: copy, runsOn } = useInlineCardCopy();
  const [doing, setDoing] = useState<Doing | null>(null);
  const [problem, setProblem] = useState("");
  const act = async (what: Doing) => {
    setDoing(what);
    setProblem("");
    try {
      await routines[what](routineId);
    } catch (error) {
      setProblem(error instanceof Error && error.message !== "" ? error.message : copy.failed);
    }
    setDoing(null);
  };
  const working = doing === null ? (running ? copy.running : null) : copy.doing[doing];
  // Beside `Turn on` stands what it allows; once on, when it starts next.
  const beside = on ? next && copy.next(next) : routine.permission;
  return (
    <div
      data-nabla-routine-card={routineId}
      data-status={running ? "running" : on ? "on" : "off"}
      role="group"
      aria-label={name}
      className="@container flex min-w-0 flex-col rounded-lg border border-border bg-card text-sm text-foreground"
    >
      <div className="flex min-w-0 items-center gap-4 px-5 pt-5 pb-3">
        <AgentFace
          agent={{
            kind: owner.kind,
            agentId: owner.id,
            teamId: owner.id,
            name: owner.name,
            driverKind: owner.driverKind,
            away: computer !== null,
          }}
          size={40}
          harness={false}
        />
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <CardName title={name} target={name} details={routine.facts} size="head" />
          <p className="text-xs wrap-anywhere text-muted-foreground">{routine.when}</p>
          {routine.task ? (
            <p className="line-clamp-2 text-xs break-keep wrap-anywhere text-muted-foreground">
              {routine.task}
            </p>
          ) : null}
        </div>
      </div>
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
                <Button
                  variant="ghost"
                  aria-label={copy.of(copy.open, name)}
                  onClick={() => openInNabla({ place: "routines", routineId })}
                >
                  {copy.open}
                </Button>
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
        {problem ? (
          <p className="flex min-w-0 items-start gap-1.5 px-2 text-xs text-muted-foreground">
            <CircleAlertIcon
              aria-hidden
              className="mt-0.5 size-3.5 shrink-0 text-destructive-foreground"
            />
            <span role="alert" className="min-w-0 wrap-anywhere">
              {problem}
            </span>
          </p>
        ) : beside ? (
          <p className="px-2 text-xs text-muted-foreground">{beside}</p>
        ) : null}
      </CardFoot>
    </div>
  );
}

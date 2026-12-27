import {
  nablaRoutineOf,
  type EnvironmentId,
  type NablaRoutineId,
  type ScheduledTaskId,
} from "@nabla-engine/contracts";

import { InlineButton } from "../components/ui/button";
import { usePrimaryEnvironmentId } from "../state/environments";
import { useNablaEmbedded } from "./nablaEmbedded";
import { openInNabla } from "./nablaOpen";

/** What a message written ahead of time is called: one of Nabla's Routines has its own name. */
export const scheduledMessageLabel = (taskId: ScheduledTaskId | undefined): string =>
  nablaRoutineOf(taskId) === null ? "Automation" : "Routine";

/** Opens the Routine in Nabla. It lives where its thread runs, so another computer's has no link. */
export function NablaRoutineLink({
  environmentId,
  routineId,
}: {
  readonly environmentId: EnvironmentId;
  readonly routineId: NablaRoutineId;
}) {
  const embedded = useNablaEmbedded();
  const here = usePrimaryEnvironmentId() === environmentId;
  if (!embedded || !here) return null;
  return (
    <InlineButton tone="muted" onClick={() => openInNabla({ place: "routines", routineId })}>
      Open routine
    </InlineButton>
  );
}

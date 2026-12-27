import { useDeadlinePassed } from "../hooks/useDeadline";
import { useNablaEmbedded } from "./nablaEmbedded";

/** Nabla finds the plan that goes on with a chat within moments of a limit (Nabla D849). */
const NEXT_PLAN_MOMENTS_MS = 5_000;

/** Whether a chat stays at the limit that ended its run, so that the banner does not flash by. */
export function useLimitStays(run: { readonly completedAt: string | null } | null): boolean {
  const insideNabla = useNablaEmbedded();
  const until = run?.completedAt ? Date.parse(run.completedAt) + NEXT_PLAN_MOMENTS_MS : null;
  const passed = useDeadlinePassed(until);
  return !insideNabla || until === null || passed;
}

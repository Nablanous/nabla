import { resolveSidebarRowStatus, type SidebarThreadStatus } from "../components/Sidebar.logic";
import { nablaThreadNeedsPerson, nablaThreadState, type NablaStateWords } from "./nablaThreadState";

/**
 * What a settled row says in place of its date (interface 6): that its thread waits for the
 * person, or that its agent still works. Anything else was settled with it.
 */
export function nablaSettledRowState(
  status: SidebarThreadStatus,
): NablaStateWords | "running" | null {
  const state = nablaThreadState(status);
  return state === "running" || nablaThreadNeedsPerson(status) ? state : null;
}

/** How many of these threads wait for the person: what their folded heading has to say. */
export const nablaWaitingCount = (
  threads: ReadonlyArray<Parameters<typeof resolveSidebarRowStatus>[0]>,
): number =>
  threads.filter((thread) => nablaThreadNeedsPerson(resolveSidebarRowStatus(thread))).length;

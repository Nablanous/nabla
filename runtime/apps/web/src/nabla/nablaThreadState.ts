import type { SidebarThreadStatus } from "../components/Sidebar.logic";

/** A state said in a word: in full ink when it waits for the person, red when it failed. */
export interface NablaStateWords {
  readonly word: string;
  readonly look?: "attention" | "err";
}

const NEEDS_YOU: NablaStateWords = { word: "Needs you", look: "attention" };
const STATES: Readonly<Record<SidebarThreadStatus, NablaStateWords | "running" | null>> = {
  approval: NEEDS_YOU,
  input: NEEDS_YOU,
  request: NEEDS_YOU,
  preparing: "running",
  working: "running",
  waiting: { word: "Waiting" },
  failed: { word: "Failed", look: "err" },
  limited: { word: "Limit reached", look: "attention" },
  ready: null,
};
const WOKE: NablaStateWords = { word: "Woke up", look: "attention" };

/** How a thread stands, as its row says it at the right end; null while its time says enough. */
export function nablaThreadState(
  status: SidebarThreadStatus,
  isWoke = false,
): NablaStateWords | "running" | null {
  return STATES[status] ?? (isWoke ? WOKE : null);
}

/** Whether a thread waits for the person: for an approval, an answer or a guest's request. */
export const nablaThreadNeedsPerson = (status: SidebarThreadStatus): boolean =>
  STATES[status] === NEEDS_YOU;

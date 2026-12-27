import type { OrchestrationV2ProjectedTurnItem } from "@nabla-engine/contracts";

import { deriveTimelineEntriesFromVisibleTurnItems } from "../../session-logic";
import { nablaWorkLine, nablaWorkLineText } from "../nablaWork.logic";

/** How far back a running step is looked for: the ones that run stand at the end. */
const LOOK_BACK = 24;
/** What an agent says or thinks is no step. */
const SPOKEN: ReadonlySet<string> = new Set(["user_message", "assistant_message", "reasoning"]);

/**
 * The step an agent works at now, in the words its own conversation uses ("Reading pricing.md");
 * null while it thinks or writes.
 */
export function nablaCrewStep(
  items: ReadonlyArray<OrchestrationV2ProjectedTurnItem>,
  workspaceRoot: string | undefined,
): string | null {
  const running = items
    .slice(-LOOK_BACK)
    .filter(({ item }) => item.status === "running" && !SPOKEN.has(item.type));
  for (const row of running.toReversed()) {
    const [entry] = deriveTimelineEntriesFromVisibleTurnItems({
      visibleTurnItems: [row],
      optimisticMessages: [],
    });
    const line = entry?.kind === "work" ? nablaWorkLine(entry.entry, workspaceRoot, true) : null;
    if (line !== null) return nablaWorkLineText(line);
  }
  return null;
}

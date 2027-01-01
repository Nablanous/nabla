import type { RunId } from "@nabla-engine/contracts";

import type { MessagesTimelineRow } from "../components/chat/MessagesTimeline.logic";
import type { ChatMessage } from "../types";
import { buildToolOf } from "./builder/buildItem";
import { receivedOrgMessageOf } from "./orgMessage.logic";

const STEER = ":steer:";

/** The run a fold belongs to: the part of a turn after a steer keys its fold `<run>:steer:<id>`. */
export function nablaFoldRunId(runId: RunId): RunId {
  const cut = runId.indexOf(STEER);
  return cut === -1 ? runId : (runId.slice(0, cut) as RunId);
}

/** Whether another agent wrote it into a turn that went on (Nabla D899, D909). */
const joinsTurn = (message: ChatMessage) =>
  (message.inputIntent === "steer" || message.inputIntent === "promoted_queued_to_steer") &&
  receivedOrgMessageOf(message) !== null;

/**
 * Names an agent once per stretch of its work (Nabla D790): the running line, the fold or the
 * builder card that opens the stretch says who works, so the replies below it do not repeat the name.
 */
export function nablaAuthorRows(rows: MessagesTimelineRow[]): MessagesTimelineRow[] {
  /** The run named last. "live" under the running line, null once a person wrote. */
  let named: string | null = null;
  let changed = false;
  const mark = (
    row: MessagesTimelineRow,
    nablaAuthor: NonNullable<MessagesTimelineRow["nablaAuthor"]>,
  ): MessagesTimelineRow => {
    changed = true;
    return { ...row, nablaAuthor };
  };
  const marked = rows.map((row) => {
    if (row.kind === "working") {
      named = "live";
      return row;
    }
    if (row.kind === "turn-fold") {
      const run = nablaFoldRunId(row.runId);
      if (named === "live" || named === run) return row;
      named = run;
      return mark(row, "here");
    }
    if (row.kind === "event") {
      const { item } = row.projectedItem;
      // A turn with a card has no fold to name its agent (`hideBuilderTurnFolds`).
      const opens = item.runId !== null && buildToolOf(item) !== undefined;
      if (!opens || named === "live" || named === item.runId) return row;
      named = item.runId;
      return mark(row, "here");
    }
    if (row.kind === "sent-message") return named === null ? row : mark(row, "above");
    if (row.kind !== "message") return row;
    if (row.message.role !== "assistant") {
      if (!joinsTurn(row.message)) named = null;
      return row;
    }
    const run = row.message.runId ?? null;
    if (named !== null && (named === "live" || named === run)) return mark(row, "above");
    named = run;
    return row;
  });
  return changed ? marked : rows;
}

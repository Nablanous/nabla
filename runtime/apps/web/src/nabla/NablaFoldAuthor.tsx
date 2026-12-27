import type { RunId } from "@nabla-engine/contracts";
import { use } from "react";

import { TimelineRowCtx, type TimelineRow } from "../components/chat/timelineRowContext";
import { NablaTurnAuthorHeader } from "./NablaTurnAuthorHeader";
import { nablaFoldRunId } from "./nablaAuthorRows";
import { useNablaEmbedded } from "./nablaEmbedded";
import { useNablaAssistantName } from "./useNablaThreadAgent";

type RowOf<Kind extends TimelineRow["kind"]> = Extract<TimelineRow, { kind: Kind }>;

/** The agent's name above `Worked for …`, where the running turn showed it above `Working for …`. */
export function NablaFoldAuthor({ row }: { readonly row: RowOf<"turn-fold"> }) {
  return useNablaEmbedded() && row.nablaAuthor === "here" ? (
    <RowAuthor runId={nablaFoldRunId(row.runId)} />
  ) : null;
}

/** The agent's name above a card that opens its turn. */
export function NablaCardAuthor({ row }: { readonly row: RowOf<"event"> }) {
  const { runId } = row.projectedItem.item;
  return useNablaEmbedded() && row.nablaAuthor === "here" && runId !== null ? (
    <RowAuthor runId={runId} />
  ) : null;
}

function RowAuthor({ runId }: { readonly runId: RunId }) {
  const ctx = use(TimelineRowCtx);
  const name = useNablaAssistantName(ctx.threadRef, ctx.runs, runId);
  return (
    <div className="px-1 pt-0.5" data-nabla-fold-author="">
      <NablaTurnAuthorHeader
        fallbackName={name}
        threadRef={ctx.threadRef}
        runs={ctx.runs}
        runId={runId}
        heading={false}
      />
    </div>
  );
}

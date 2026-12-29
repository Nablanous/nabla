import { useState } from "react";

import { Button } from "../../components/ui/button";
import { Skeleton } from "../../components/ui/skeleton";
import { CardFoot } from "../inlineCard/CardFoot";
import { CANCELLED_REPLY, cardText, reviewText } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { NablaErrorState } from "../ui";
import { outcomeText } from "./buildCard.logic";
import type { AgentChangePlan, AgentChangeResult, AgentChangeRow } from "./builderHost";
import { BuildFrame, Note } from "./parts";
import { type BuildCardState, reasonOf } from "./useBuildCard";
import { useHostSource } from "./useHostSource";

const labels = {
  name: "Name",
  description: "Description",
  instructions: "Instructions",
  model: "Model",
  effort: "Effort",
  skills: "Skills",
};
const textOf = (value: string | readonly string[]) =>
  (typeof value === "string" ? value : value.join(", ")) || "None";
const shown = (value: string | readonly string[], field?: string) =>
  field === "instructions"
    ? reviewText(textOf(value), "Hidden")
    : cardText(textOf(value), "Hidden");

// Never offer an approval for a value the screen had to hide.
function reviewable(row: AgentChangeRow): AgentChangeRow {
  if (row.status !== "ready") return row;
  const values = [row.name ?? row.id, ...(row.affected ?? [])];
  const visible = Object.entries(row.diff ?? {}).every(([field, pair]) =>
    pair.every((value) => shown(value, field) === textOf(value)),
  );
  return visible && values.every((value) => shown(value) === textOf(value))
    ? row
    : { ...row, status: "failed", reason: "Review this agent in Agent Hub" };
}

function ChangeRow({ row }: { readonly row: AgentChangeRow }) {
  const status =
    row.status === "ready"
      ? row.action === "remove"
        ? "Remove"
        : "Edit"
      : row.status === "unchanged"
        ? "No changes"
        : row.status === "saved"
          ? "Saved"
          : row.status === "removed"
            ? "Removed"
            : "Not saved";
  return (
    <li className="flex min-w-0 flex-col gap-1 py-1.5 text-sm">
      <div className="flex items-baseline justify-between gap-2">
        <span className="min-w-0 wrap-anywhere">
          <span className="font-medium">{shown(row.name ?? row.id)}</span>
          {/* Two agents can share a name. */}
          {row.name && row.name !== row.id && (
            <span className="ms-1.5 text-xs text-muted-foreground">{row.id}</span>
          )}
        </span>
        <span className="shrink-0 text-xs text-muted-foreground">{status}</span>
      </div>
      {row.status === "ready" && row.removesInstructions && (
        <p className="text-xs text-muted-foreground">Instructions will also be removed.</p>
      )}
      {row.reason && <p className="text-xs text-destructive">{shown(row.reason)}</p>}
      {row.affected?.map((who) => (
        <p key={who} className="text-xs wrap-anywhere">
          Stops {shown(who)}
        </p>
      ))}
      {Object.entries(row.diff ?? {}).map(([key, values]) => (
        <div key={key} className="grid grid-cols-2 gap-x-3 gap-y-0.5 text-sm">
          <span className="col-span-2 text-xs font-medium">
            {labels[key as keyof typeof labels]}
          </span>
          <span className="whitespace-pre-wrap text-muted-foreground wrap-anywhere">
            <span className="sr-only">Before </span>
            {values[0].length > 0 ? shown(values[0], key) : <em>None</em>}
          </span>
          <span className="whitespace-pre-wrap wrap-anywhere">
            <span className="sr-only">After </span>
            {values[1].length > 0 ? shown(values[1], key) : <em>None</em>}
          </span>
        </div>
      ))}
    </li>
  );
}

export function ChangeAgentsCard({
  card,
  plan,
}: {
  readonly card: BuildCardState;
  readonly plan: AgentChangePlan;
}) {
  // An older host can still expose agentChanges on its remote builder.
  const host = card.computer ? undefined : card.builder?.agentChanges;
  const copy = useInlineCardCopy();
  const source = host?.preview(plan);
  const read = useHostSource(source);
  const [receipt, setReceipt] = useState<AgentChangeResult | null>(null);
  const retry = receipt?.retryable === true;
  const result = retry ? read?.data : (receipt ?? read?.data);
  const rows = result?.rows.map(reviewable) ?? [];
  const ready = rows.filter((row) => row.status === "ready" && row.version !== undefined);
  const removing = ready.filter((row) => row.action === "remove").length;
  const remove = `Remove ${removing} agent${removing === 1 ? "" : "s"}`;
  const approve =
    removing === 0
      ? "Save changes"
      : removing === ready.length
        ? remove
        : `Save and ${remove.toLowerCase()}`;
  const cancelled = result?.status === "dismissed" || card.reply === CANCELLED_REPLY;
  const asking = card.open && result?.status === "preview" && !cancelled && !!host;
  const decide = (accept: boolean) => {
    if (!asking || !host) return;
    void card.save(async () => {
      const versions = accept
        ? Object.fromEntries(
            ready.flatMap((row) => (row.version ? [[row.id, row.version] as const] : [])),
          )
        : undefined;
      const done = await host.decide(plan, versions);
      setReceipt(done);
      if (done.retryable) return null;
      if (done.status === "dismissed") return CANCELLED_REPLY;
      const changed = (row: AgentChangeRow) => row.status === "removed" || row.status === "saved";
      return outcomeText(
        done.rows.filter(changed).map((row) => `${row.status} ${row.id}`),
        done.rows.filter((row) => !changed(row)).map((row) => row.id),
        done.rows.flatMap((row) => (row.reason ? [`${row.id}: ${row.reason}`] : [])),
      );
    });
  };
  return (
    <BuildFrame
      tool="nabla_change_agents"
      label="Agent changes"
      reopen={!host || result?.status === "preview" ? card.reopen : undefined}
      foot={
        (asking || (!host && card.open && !cancelled)) && (
          <CardFoot
            answers={
              <>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={card.busy}
                  onClick={() => (host ? decide(false) : card.answer(CANCELLED_REPLY))}
                >
                  Cancel
                </Button>
                {asking && ready.length > 0 && (
                  <Button
                    size="sm"
                    variant={removing ? "destructive" : "default"}
                    disabled={card.busy}
                    onClick={() => decide(true)}
                  >
                    {approve}
                  </Button>
                )}
              </>
            }
          >
            {ready.some((row) => row.diff) && (
              <span className="pl-2 text-xs text-muted-foreground">Before → After</span>
            )}
          </CardFoot>
        )
      }
    >
      <p className="text-base font-medium">Agent changes</p>
      {cancelled ? (
        <Note title="Cancelled" />
      ) : !host ? (
        <Note title={copy.notHere} />
      ) : read?.phase === "failed" && !receipt ? (
        <NablaErrorState
          title={reasonOf(read.error) || "Couldn't load agent changes"}
          onRetry={source?.retry}
        />
      ) : !result ? (
        <Skeleton className="h-12" aria-label="Loading" />
      ) : (
        <ul className="divide-y divide-border">
          {rows.map((row) => (
            <ChangeRow key={row.id} row={row} />
          ))}
        </ul>
      )}
      {retry && asking && <Note title="Couldn't save changes. Try again." />}
      {card.problem && (
        <NablaErrorState
          title={card.problem.title}
          detail={card.problem.detail}
          onRetry={card.resend}
        />
      )}
    </BuildFrame>
  );
}

import type { EnvironmentId } from "@nabla-engine/contracts";
import { useState } from "react";

import { Button } from "../../components/ui/button";
import { Skeleton } from "../../components/ui/skeleton";
import { CardFoot } from "../inlineCard/CardFoot";
import { CANCELLED_REPLY, cardText, reviewText } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { NablaErrorState } from "../ui";
import type { AgentChangePlan, AgentChangeResult, AgentChangeRow } from "./builderHost";
import { ChangeTeamRows, useChangeTeams } from "./ChangeTeamRows";
import { BuilderAgentIcon, BuildFrame, Note, placeOf, Working } from "./parts";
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

function ChangeRow({ row, away }: { readonly row: AgentChangeRow; readonly away: boolean }) {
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
      <div className="flex min-w-0 items-center gap-3">
        <BuilderAgentIcon
          agentId={row.id}
          name={shown(row.name ?? row.id)}
          driver={row.harnessId ?? null}
          picture={row.picture}
          away={away}
          size={32}
        />
        <span className="min-w-0 flex-1 wrap-anywhere">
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
  environmentId,
}: {
  readonly environmentId: EnvironmentId;
  readonly card: BuildCardState;
  readonly plan: AgentChangePlan;
}) {
  const host = card.builder?.agentChanges;
  const copy = useInlineCardCopy();
  const { teams: proposed, ...agentPlan } = plan;
  const teams = useChangeTeams(card, plan, environmentId);
  const withTeams = !!proposed?.length;
  const withAgents = plan.changes.length > 0;
  const source = withAgents ? host?.preview(agentPlan) : undefined;
  const read = useHostSource(source);
  const [receipt, setReceipt] = useState<AgentChangeResult | null>(null);
  const localOnly =
    read?.phase === "failed" &&
    !receipt &&
    read.error instanceof Error &&
    "local" in read.error &&
    read.error.local === true;
  const available = withAgents ? !!host && !localOnly : withTeams && !!card.builder;
  const retry = receipt?.retryable === true;
  const result = retry ? read?.data : (receipt ?? read?.data);
  const rows = result?.rows.map(reviewable) ?? [];
  const ready = rows.filter((row) => row.status === "ready" && row.version !== undefined);
  const removing = ready.filter((row) => row.action === "remove").length;
  const remove = `Remove ${removing} agent${removing === 1 ? "" : "s"}`;
  const agentApproval =
    removing === 0
      ? "Save changes"
      : removing === ready.length
        ? remove
        : `Save and ${remove.toLowerCase()}`;
  const cancelled = result?.status === "dismissed" || card.reply === CANCELLED_REPLY;
  const label = !withTeams
    ? "Agent changes"
    : withAgents
      ? `${plan.changes.length + proposed.length} changes`
      : proposed.length === 1
        ? "New team"
        : "New teams";
  const saves = ready.length - removing + teams.count;
  const approve = !withTeams
    ? agentApproval
    : !withAgents
      ? `Create ${teams.count} team${teams.count === 1 ? "" : "s"}`
      : !removing
        ? `Save ${saves} change${saves === 1 ? "" : "s"}`
        : saves
          ? `Save ${saves} and ${remove.toLowerCase()}`
          : remove;
  const preview = result?.status === "preview";
  const active = card.open && !cancelled && !(withTeams && card.resend);
  const asking = active && available && (!withAgents || preview || (withTeams && !!result));
  const made =
    teams.made ??
    (cancelled
      ? new Set<string>()
      : result && !preview && !withTeams
        ? new Set(
            rows
              .filter((row) => row.status === "saved" || row.status === "removed")
              .map((row) => row.id),
          )
        : null);
  const decide = (accept: boolean) => {
    if (!asking) return;
    void card.save(async () => {
      // The agent endpoint rejects an acceptance with no reviewed versions. Agents decided before a
      // reload stay changed, so cancelling the rest still answers with them.
      if (!withAgents || !preview || !host || (accept && ready.length === 0)) {
        return teams.finish(rows, accept ? "create" : "skip");
      }
      const versions = accept
        ? Object.fromEntries(
            ready.flatMap((row) => (row.version ? [[row.id, row.version] as const] : [])),
          )
        : undefined;
      const done = await host.decide(agentPlan, versions);
      setReceipt(done);
      if (done.retryable) return null;
      if (done.status === "dismissed" || !accept) return CANCELLED_REPLY;
      return teams.finish(done.rows, "create");
    });
  };
  const retryTeam = (id: string) => void card.save(() => teams.finish(rows, "retry", id));
  const actions =
    withTeams && card.busy ? (
      <Working word="Saving…" />
    ) : teams.failed ? (
      <Button
        size="sm"
        variant="ghost"
        onClick={() => void card.save(() => teams.finish(rows, "skip"))}
      >
        {copy.skip}
      </Button>
    ) : (
      <>
        <Button
          size="sm"
          variant="ghost"
          disabled={card.busy}
          onClick={() =>
            (withAgents && available) || teams.started
              ? decide(false)
              : card.answer(CANCELLED_REPLY)
          }
        >
          Cancel
        </Button>
        {asking && (withTeams || ready.length > 0) && !(teams.started && !teams.count) && (
          <Button
            size="sm"
            variant={removing ? "destructive" : "default"}
            disabled={card.busy || !!teams.verify || saves + removing === 0}
            onClick={() => decide(true)}
          >
            {approve}
          </Button>
        )}
      </>
    );
  return (
    <BuildFrame
      tool="nabla_change_agents"
      label={label}
      place={available && card.computer ? placeOf(copy, card.computer, made) : null}
      reopen={withTeams || !available || preview ? card.reopen : undefined}
      foot={
        (asking || (!available && active)) && (
          <CardFoot answers={actions}>
            {ready.some((row) => row.diff) && (
              <span className="pl-2 text-xs text-muted-foreground">Before → After</span>
            )}
          </CardFoot>
        )
      }
    >
      <p className="text-base font-medium">{label}</p>
      {cancelled ? (
        <Note title="Cancelled" />
      ) : !available ? (
        <Note title={copy.notHere} />
      ) : read?.phase === "failed" && !receipt ? (
        <NablaErrorState
          title={reasonOf(read.error) || "Couldn't load agent changes"}
          onRetry={source?.retry}
        />
      ) : withAgents && !result ? (
        <Skeleton className="h-12" aria-label="Loading" />
      ) : (
        <ul className="divide-y divide-border">
          {rows.map((row) => (
            <ChangeRow key={row.id} row={row} away={card.computer !== null} />
          ))}
          {withTeams && (
            <ChangeTeamRows
              environmentId={environmentId}
              teams={teams}
              teamsOnly={!withAgents}
              choosing={asking && !card.busy && !teams.failed}
              onRetry={asking && !card.busy ? retryTeam : undefined}
            />
          )}
        </ul>
      )}
      {retry && asking && <Note title="Couldn't save changes. Try again." />}
      {card.problem && (
        <NablaErrorState
          title={card.problem.title}
          detail={card.problem.detail}
          onRetry={teams.verify ?? card.resend}
        />
      )}
    </BuildFrame>
  );
}

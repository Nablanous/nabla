import type { EnvironmentId, NablaBuildTeamInput } from "@nabla-engine/contracts";
import * as Schema from "effect/Schema";
import { ChevronRightIcon } from "lucide-react";
import { useEffect, useEffectEvent, useState } from "react";

import { Button } from "../../components/ui/button";
import { useLocalStorage } from "../../hooks/useLocalStorage";
import { cardText, reviewText } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { useNablaAgentsSnapshot } from "../nablaAgents";
import { closedMembers, labelsIn, outcomeText, toggled } from "./buildCard.logic";
import type { AgentChangePlan, AgentChangeRow } from "./builderHost";
import { saveTeam } from "./capabilityActions";
import { BuildTexts, PickRow } from "./parts";
import { Team, useAgentLooks } from "./TeamCard";
import { type BuildCardState, isUnreached, reasonOf } from "./useBuildCard";

const TeamProgress = Schema.NullOr(
  Schema.Struct({
    picked: Schema.Array(Schema.String),
    created: Schema.Array(Schema.String),
    working: Schema.optional(Schema.String),
  }),
);

const hiddenReason = "Contains hidden text";
const created = (id: string) => `created ${id}`;

function visible(team: NablaBuildTeamInput) {
  return (
    [team.name, team.goal, ...team.members.map(({ role }) => role)].every(
      (value) => cardText(value, "") === value,
    ) && team.members.every(({ task }) => !task || reviewText(task, "Hidden") === task)
  );
}

export function useChangeTeams(
  card: BuildCardState,
  plan: AgentChangePlan,
  environmentId: EnvironmentId,
) {
  const { agents } = useNablaAgentsSnapshot(environmentId);
  const { teams = [], changes } = plan;
  const { reply, builder } = card;
  const teamsOnly = changes.length === 0 && teams.length > 0;
  const storageKey =
    "nabla:inline-card:teams:v1:" + JSON.stringify([environmentId, plan.threadId, plan.messageId]);
  const [stored, store] = useLocalStorage(storageKey, null, TeamProgress);
  const progress = teamsOnly ? stored : null;
  const made =
    reply === null
      ? null
      : labelsIn(reply, [
          ...changes.map(({ id, action }) => `${action === "edit" ? "saved" : "removed"} ${id}`),
          ...teams.map(({ id }) => created(id)),
        ]);
  const picked = card.picked ?? new Set(progress?.picked ?? teams.map(({ id }) => id));
  const reasons = reply?.split("\n").slice(1);
  const rows = teams.map((team) => {
    const { id } = team;
    const key = "team:" + id;
    const hidden = !visible(team);
    const saved =
      made?.has(created(id)) ?? (card.saved.has(key) || !!progress?.created.includes(id));
    const failure = card.reviews.get(key)?.failure;
    const reason = reasons?.find((line) => line.startsWith(id + ": "))?.slice(id.length + 2);
    return {
      team,
      key,
      hidden,
      saved,
      closed: closedMembers(team, agents),
      picked: !hidden && picked.has(id),
      error: hidden ? hiddenReason : saved ? undefined : reply === null ? failure?.message : reason,
      failure,
    };
  });
  const failed = rows.some(({ failure }) => failure);
  const count = rows.filter((row) => row.picked && !row.saved).length;
  const pick = (id: string) => card.pick(toggled(picked, id));

  const interrupted = rows.find(({ team }) => team.id === progress?.working);
  const check = async () => {
    if (!interrupted || !progress) return false;
    const fallback = "Couldn't check whether the team was created";
    if (!builder?.matchesStructure) throw new Error(fallback);
    try {
      const saved = await builder.matchesStructure(interrupted.team);
      const ids = saved ? [...progress.created, interrupted.team.id] : progress.created;
      store({ picked: progress.picked, created: ids });
      return saved;
    } catch (error) {
      if (!(error instanceof Error)) throw error;
      throw new Error(cardText(error.message, fallback), { cause: error });
    }
  };
  const verify = () =>
    void card.save(async () => {
      await check();
      return null;
    });
  const recover = useEffectEvent(verify);
  const forget = useEffectEvent(() => store(null));
  const shouldForget = card.answered && !!progress;
  const shouldCheck = !!interrupted && card.open && !card.busy && !card.problem && !!builder;
  // oxlint-disable-next-line engine/no-unreasoned-state-sync -- Reconcile an interrupted write with the host and remove receipts once the chat has the answer.
  useEffect(() => {
    if (shouldForget) forget();
    else if (shouldCheck) recover();
  }, [shouldForget, shouldCheck]);

  // The running save holds the pre-click snapshot, so collect this pass's results as we go.
  const finish = async (
    agents: readonly AgentChangeRow[],
    action: "create" | "retry" | "skip",
    retryId?: string,
  ) => {
    const changed = (row: AgentChangeRow) => row.status === "removed" || row.status === "saved";
    const completed = agents.filter(changed).map((row) => `${row.status} ${row.id}`);
    const left = agents.filter((row) => !changed(row)).map((row) => row.id);
    const why = agents.flatMap((row) => (row.reason ? [`${row.id}: ${row.reason}`] : []));
    const recovered = interrupted && (await check());
    const ids = rows
      .filter((row) => row.saved || (recovered && row === interrupted))
      .map(({ team }) => team.id);
    const remember = (working?: string) => {
      if (teamsOnly) store({ picked: [...picked], created: ids, working });
    };
    let pending = false;
    for (const row of rows) {
      const { team, key, closed } = row;
      const { id } = team;
      const forgotten = !teamsOnly && action === "skip" && !failed && !row.hidden;
      if (ids.includes(id) || (forgotten && (await builder?.matchesStructure?.(team)))) {
        completed.push(created(id));
        continue;
      }
      if (!row.picked) {
        left.push(id);
        if (row.hidden) why.push(`${id}: ${hiddenReason}`);
        continue;
      }
      if (action === "skip") {
        left.push(id);
        if (row.failure) why.push(`${id}: ${row.failure.reason ?? row.failure.message}`);
        continue;
      }
      if (!builder || (action === "retry" && retryId !== id)) {
        pending = true;
        continue;
      }
      try {
        const closedIds = closed.map(({ agentId }) => agentId);
        remember(id);
        await card.once(key, () => saveTeam(builder, team, closedIds));
        ids.push(id);
        card.review(key, { failure: null });
        completed.push(created(id));
      } catch (error) {
        pending = true;
        const fallback = "Couldn't create team";
        const message =
          error instanceof Error && error.message ? cardText(error.message, fallback) : fallback;
        const detail = cardText(reasonOf(error), "");
        const failure = {
          key,
          message: detail || message,
          reason: isUnreached(error) ? message : detail || message,
        };
        card.review(key, { failure });
      }
      remember();
    }
    return pending ? null : outcomeText(completed, left, why);
  };
  return {
    rows,
    made,
    count,
    failed,
    pick,
    finish,
    started: teamsOnly && (!!progress || rows.some((row) => row.saved)),
    verify: interrupted ? verify : undefined,
  };
}

export function ChangeTeamRows(props: {
  readonly environmentId: EnvironmentId;
  readonly teams: ReturnType<typeof useChangeTeams>;
  readonly teamsOnly: boolean;
  readonly choosing: boolean;
  readonly onRetry: ((id: string) => void) | undefined;
}) {
  const { environmentId, teams, teamsOnly, choosing, onRetry } = props;
  const copy = useInlineCardCopy();
  const lookOf = useAgentLooks(environmentId);
  const [expanded, expand] = useState<ReadonlySet<string>>(
    () => new Set(teamsOnly ? teams.rows.slice(0, 1).map(({ team }) => team.id) : []),
  );
  return teams.rows.map(({ team, closed, picked, saved, error, hidden, failure }) => {
    const { id, lead, members } = team;
    const name = cardText(team.name, id);
    const leader = lookOf(lead);
    const open = expanded.has(id);
    const selected = teams.made === null ? picked && !failure : saved;
    const names = closed.map(({ name }) => name);
    return (
      <li key={id} className={selected || error ? "py-1.5" : "py-1.5 opacity-65"}>
        <PickRow
          checkFirst
          name={name}
          icon={leader.face(32)}
          sub={
            <span className="text-xs wrap-anywhere text-muted-foreground">
              Led by {leader.name}
            </span>
          }
          picked={selected}
          mark={saved ? "Created" : undefined}
          onPick={choosing && !hidden && !saved ? () => teams.pick(id) : undefined}
        >
          {!hidden && (
            <span className="relative z-10">
              <Button
                size="sm"
                variant="ghost"
                aria-expanded={open}
                aria-label={`Show ${name}`}
                onClick={() => expand(toggled(expanded, id))}
              >
                <ChevronRightIcon aria-hidden className={open ? "rotate-90" : undefined} />
              </Button>
            </span>
          )}
        </PickRow>
        {!hidden && !saved && teams.made === null && closed.length > 0 && (
          <p className="px-2 text-xs wrap-anywhere">
            {copy.opensNext(names)}
            {names.length > 1 && ` · ${names.join(", ")}`}
          </p>
        )}
        {error && (
          <div className="flex items-center justify-between gap-2 px-2 text-xs text-destructive">
            <span className="wrap-anywhere">{cardText(error, "Couldn't create team")}</span>
            {failure && onRetry && (
              <Button size="sm" variant="ghost" onClick={() => onRetry(id)}>
                {copy.retry}
              </Button>
            )}
          </div>
        )}
        {open && !hidden && (
          <div className="flex min-w-0 flex-col items-start gap-2 px-2 pt-2">
            <p className="text-sm wrap-anywhere">{team.goal}</p>
            <div className="w-full">
              <Team environmentId={environmentId} lead={lead} members={members} />
            </div>
            <BuildTexts
              texts={[
                { title: `${copy.lead} · ${leader.name}`, text: team.goal },
                ...members.map(({ agent, role, task }) => ({
                  title: `${lookOf(agent).name} · ${role}`,
                  text: task ?? "",
                })),
              ]}
            />
          </div>
        )}
      </li>
    );
  });
}

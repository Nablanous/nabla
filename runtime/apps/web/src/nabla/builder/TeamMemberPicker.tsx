import type { EnvironmentId, NablaBuildAskInput } from "@nabla-engine/contracts";
import { PlusIcon, SearchIcon } from "lucide-react";
import { useState } from "react";

import { Button } from "../../components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupInput } from "../../components/ui/input-group";
import { usePrimaryEnvironmentId } from "../../state/environments";
import { CardFoot } from "../inlineCard/CardFoot";
import { cardText } from "../inlineCard/inlineCard.logic";
import { type InlineCardCopy, useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { useNablaAgentsSnapshot } from "../nablaAgents";
import { openInNabla } from "../nablaOpen";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import { BuilderAgentIcon, BuildFrame, Note, PickRow } from "./parts";
import {
  buildTeamPickerCandidates,
  extractTeamPickerSelection,
  formatTeamPickerReply,
  groupTeamPickerCandidates,
  parseTeamPickerReply,
  toggleTeamPickerAgent,
  toggleTeamPickerChoice,
  toggleTeamPickerLead,
  type TeamPickerCandidate,
} from "./teamMemberPicker.logic";
import type { BuildCardState } from "./useBuildCard";
import { useHostSource } from "./useHostSource";
import { useModelName } from "./useModelName";

const SEARCH_THRESHOLD = 6;
const FALLBACK_CREATE_CHOICE = "Create new specialized agents";

function LeadToggle(props: {
  readonly name: string;
  readonly copy: InlineCardCopy;
  readonly isLead: boolean;
  readonly onToggle: (() => void) | undefined;
}) {
  const { copy, isLead } = props;
  if (!props.onToggle) {
    return isLead ? <span className="text-xs text-muted-foreground">{copy.lead}</span> : null;
  }
  return (
    <Button
      variant={isLead ? "ghost" : "ghost-muted"}
      size="xs"
      aria-pressed={isLead}
      aria-label={copy.setLeadOf(props.name)}
      onClick={props.onToggle}
      // 줄 전체를 누르는 체크 위에 선다.
      className="relative z-10"
    >
      {isLead ? copy.lead : copy.setLead}
    </Button>
  );
}

/** The agents of a new team, picked in the chat (`nabla_build_ask` with `agentPicker: true`). */
export function TeamMemberPicker(props: {
  readonly input: NablaBuildAskInput;
  readonly card: BuildCardState;
  readonly environmentId: EnvironmentId;
}) {
  const { input, card, environmentId } = props;
  const copy = useInlineCardCopy();
  const { agents, installed } = useNablaAgentsSnapshot(environmentId);
  const away = usePrimaryEnvironmentId() !== environmentId;
  const basesSource = useHostSource(card.builder?.bases);
  const modelName = useModelName(environmentId);
  const [query, setQuery] = useState("");

  const candidates = buildTeamPickerCandidates(
    agents,
    installed,
    basesSource?.data ?? null,
    modelName,
  );
  const providedChoices = input.choices ?? [];
  const choiceLabels =
    providedChoices.length > 0
      ? providedChoices.map(({ label }) => label)
      : candidates.length === 0
        ? [FALLBACK_CREATE_CHOICE]
        : [];
  const allowMultiple = input.multiple !== false;
  const picked =
    card.reply === null
      ? (card.picked ?? new Set<string>())
      : parseTeamPickerReply(card.reply, candidates, choiceLabels);
  const { agentIds, leadId, choiceLabels: pickedChoices } = extractTeamPickerSelection(picked);
  const count = agentIds.size + pickedChoices.size;

  // 답한 카드는 고른 것만 남긴다.
  const wanted = query.trim().toLowerCase();
  const shown = candidates.filter(({ id, name, description }) =>
    card.open
      ? wanted === "" || [name, id, description].some((text) => text.toLowerCase().includes(wanted))
      : agentIds.has(id),
  );
  const { specialized, providers } = groupTeamPickerCandidates(shown);
  const groups = [
    { key: "specialized", label: copy.specialized, items: specialized },
    { key: "providers", label: copy.providers, items: providers },
  ].filter(({ items }) => items.length > 0);
  const choices = card.open
    ? choiceLabels
    : choiceLabels.filter((label) => pickedChoices.has(label));
  const waiting = card.open
    ? candidates.find(({ id, leadsOnly }) => leadsOnly && agentIds.has(id) && id !== leadId)
    : undefined;

  const row = (candidate: TeamPickerCandidate) => (
    <PickRow
      key={candidate.id}
      data-nabla-team-picker-agent={candidate.id}
      data-nabla-team-picker-kind={candidate.kind}
      name={candidate.name}
      sub={candidate.modelName}
      icon={
        <BuilderAgentIcon
          agentId={candidate.id}
          name={candidate.name}
          driver={candidate.driver}
          profileIcon={candidate.profileIcon}
          profileColor={candidate.profileColor}
          profileHead={candidate.profileHead}
          away={away}
          size={32}
        />
      }
      picked={agentIds.has(candidate.id)}
      onPick={
        card.open
          ? () => card.pick(toggleTeamPickerAgent(picked, candidate.id, allowMultiple))
          : undefined
      }
    >
      {allowMultiple && agentIds.has(candidate.id) ? (
        <LeadToggle
          name={candidate.name}
          copy={copy}
          isLead={leadId === candidate.id}
          onToggle={
            card.open ? () => card.pick(toggleTeamPickerLead(picked, candidate.id)) : undefined
          }
        />
      ) : null}
    </PickRow>
  );

  return (
    <BuildFrame
      tool="nabla_build_ask"
      foot={
        card.open && card.problem === null ? (
          <CardFoot
            answers={
              <NablaApprovalActions
                approve={{
                  label: copy.continue,
                  onClick: () => {
                    const reply = formatTeamPickerReply(candidates, choiceLabels, picked);
                    if (reply.length > 0) card.answer(reply);
                  },
                  disabled: count === 0,
                }}
              />
            }
          >
            {allowMultiple ? (
              <span data-nabla-team-picker-count="" className="px-2 text-xs text-muted-foreground">
                {count === 0
                  ? copy.selectTeam
                  : count === 1 && agentIds.size === 1
                    ? copy.selectOneMore
                    : copy.selectedCount(count)}
              </span>
            ) : null}
          </CardFoot>
        ) : undefined
      }
    >
      <div className="flex min-w-0 flex-col gap-3" data-nabla-team-picker="">
        <p className="text-sm font-medium break-keep wrap-anywhere text-foreground">
          {cardText(input.question, copy.hidden)}
        </p>
        {card.open && candidates.length > SEARCH_THRESHOLD ? (
          <InputGroup>
            <InputGroupAddon>
              <SearchIcon aria-hidden />
            </InputGroupAddon>
            <InputGroupInput
              type="search"
              value={query}
              onChange={(event) => setQuery(event.currentTarget.value)}
              placeholder={copy.findAgent}
              aria-label={copy.findAgent}
            />
          </InputGroup>
        ) : null}
        {card.open && groups.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {candidates.length === 0 ? copy.noAgents : copy.noMatch}
          </p>
        ) : null}
        {groups.map(({ key, label, items }) => (
          <section key={key} data-nabla-team-picker-section={key} className="flex flex-col gap-1">
            {groups.length > 1 ? (
              <h3 className="text-xs font-medium text-muted-foreground">{label}</h3>
            ) : null}
            <div
              role="group"
              aria-label={label}
              className="-mx-2 grid grid-cols-1 gap-x-4 @[30rem]:grid-cols-2"
            >
              {items.map(row)}
            </div>
          </section>
        ))}
        {choices.length > 0 ? (
          <div className="-mx-2 grid grid-cols-1 gap-x-4 @[30rem]:grid-cols-2">
            {choices.map((label) => (
              <PickRow
                key={label}
                name={label}
                icon={<PlusIcon className="size-4 text-muted-foreground" />}
                picked={pickedChoices.has(label)}
                onPick={
                  card.open ? () => card.pick(toggleTeamPickerChoice(picked, label)) : undefined
                }
              />
            ))}
          </div>
        ) : null}
        {waiting ? (
          <Note title={copy.leadsOnly(waiting.name)}>
            {away ? null : (
              <Button
                variant="outline"
                size="sm"
                onClick={() => void openInNabla({ place: "agents", agentId: waiting.id })}
              >
                {copy.openAgentHub}
              </Button>
            )}
          </Note>
        ) : null}
      </div>
      {card.open && card.problem !== null ? (
        <NablaErrorState title={card.problem.title} onRetry={card.resend} />
      ) : null}
    </BuildFrame>
  );
}

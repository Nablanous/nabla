import type { EnvironmentId, NablaBuildAskInput } from "@nabla-engine/contracts";

import { CardFoot } from "../inlineCard/CardFoot";
import { cardText } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import { labelsIn, toggled } from "./buildCard.logic";
import { BuildFrame, ChoiceList } from "./parts";
import { TeamMemberPicker } from "./TeamMemberPicker";
import type { BuildCardState } from "./useBuildCard";

export function AskCard(props: {
  readonly input: NablaBuildAskInput;
  readonly card: BuildCardState;
  readonly environmentId: EnvironmentId;
}) {
  const { input, card, environmentId } = props;
  const copy = useInlineCardCopy();
  if (input.agentPicker === true) {
    return <TeamMemberPicker input={input} card={card} environmentId={environmentId} />;
  }
  const choices = input.choices ?? [];
  const labels = choices.map((choice) => choice.label);
  const picked = card.reply === null ? (card.picked ?? new Set()) : labelsIn(card.reply, labels);
  const answer = (picks: ReadonlySet<string>) =>
    card.answer(labels.filter((label) => picks.has(label)).join(", "));
  const pick = (label: string) => {
    if (input.multiple === true) {
      card.pick(toggled(picked, label));
      return;
    }
    const next = new Set([label]);
    card.pick(next);
    answer(next);
  };
  const textOf = (text: string | undefined) => (text && cardText(text, "")) || undefined;
  return (
    <BuildFrame
      tool="nabla_build_ask"
      foot={
        card.open && card.problem === null && input.multiple === true ? (
          <CardFoot
            answers={
              <NablaApprovalActions
                approve={{
                  label: copy.continue,
                  onClick: () => answer(picked),
                  disabled: picked.size === 0,
                }}
              />
            }
          >
            <span className="px-2 text-xs text-muted-foreground">
              {picked.size > 0 ? copy.selectedCount(picked.size) : copy.selectMultiple}
            </span>
          </CardFoot>
        ) : undefined
      }
    >
      <ChoiceList
        question={cardText(input.question, copy.hidden)}
        description={textOf(input.description)}
        choices={choices.map(({ label, description, badge }) => ({
          value: label,
          label: cardText(label, copy.hidden),
          description: textOf(description),
          badge: textOf(badge),
        }))}
        picked={picked}
        multiple={input.multiple === true}
        selectedLabel={copy.selected}
        onPick={card.open ? pick : undefined}
      />
      {card.open && card.problem !== null ? (
        <NablaErrorState title={card.problem.title} onRetry={card.resend} />
      ) : null}
    </BuildFrame>
  );
}

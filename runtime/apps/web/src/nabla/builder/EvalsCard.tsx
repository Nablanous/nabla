import type { NablaBuildEvalsInput } from "@nabla-engine/contracts";

import { CardFoot } from "../inlineCard/CardFoot";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import { evalIdFor, labelsIn, outcomeText, toggled } from "./buildCard.logic";
import type { NablaBuilder } from "./builderHost";
import { BuildFrame, BuildTexts, ChoiceList, Note } from "./parts";
import type { BuildCardState } from "./useBuildCard";

export function EvalsCard(props: {
  readonly input: NablaBuildEvalsInput;
  readonly card: BuildCardState;
}) {
  const { input, card } = props;
  const { builder, problem } = card;
  const names = input.evals.map((item) => item.name);
  const picked =
    card.reply === null ? (card.picked ?? new Set(names)) : labelsIn(card.reply, names);
  const save = async (host: NablaBuilder) => {
    const evals = input.evals
      .filter((item) => picked.has(item.name))
      .map((item) => ({ ...item, id: evalIdFor(input.targetId, item.id) }));
    for (const item of evals) {
      await card.once(`eval:${item.id}`, () => host.saveEval(item));
      await card.once(`attach:${item.id}`, () => host.attachEval(item, input));
    }
    return outcomeText(evals.map((item) => item.name));
  };
  const run = builder ? () => card.save(() => save(builder)) : undefined;
  const texts = input.evals.map((item) => ({
    title: item.name,
    text: [item.description, ...item.criteria.map((criterion) => `• ${criterion}`)].join("\n"),
  }));
  return (
    <BuildFrame
      tool="nabla_build_evals"
      foot={
        card.open ? (
          <CardFoot
            answers={
              run && problem === null ? (
                <NablaApprovalActions
                  approve={{
                    label: "Create",
                    onClick: run,
                    busy: card.busy,
                    disabled: picked.size === 0,
                  }}
                  reject={{
                    label: "Skip",
                    onClick: () => card.answer(outcomeText([], ["Evals"])),
                  }}
                />
              ) : null
            }
          >
            <BuildTexts
              texts={
                problem?.detail ? [{ title: problem.title, text: problem.detail }, ...texts] : texts
              }
            />
          </CardFoot>
        ) : undefined
      }
    >
      <ChoiceList
        question={input.question}
        choices={names.map((name) => ({ value: name, label: name }))}
        picked={picked}
        multiple
        onPick={card.open && !card.busy ? (name) => card.pick(toggled(picked, name)) : undefined}
      />
      {!card.open ? null : run === undefined ? (
        <Note title="Open on this chat's computer" />
      ) : problem === null ? null : (
        <NablaErrorState title={problem.title} onRetry={card.resend ?? run} />
      )}
    </BuildFrame>
  );
}

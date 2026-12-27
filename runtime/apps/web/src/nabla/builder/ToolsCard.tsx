import {
  type EnvironmentId,
  type NablaBuildToolsInput,
  studioToolOf,
} from "@nabla-engine/contracts";

import { CardFoot } from "../inlineCard/CardFoot";
import { cardText } from "../inlineCard/inlineCard.logic";
import { useInlineCardCopy } from "../inlineCard/inlineCardCopy";
import { NablaApprovalActions, NablaErrorState } from "../ui";
import { labelsIn, outcomeText, toggled } from "./buildCard.logic";
import type { NablaBuilder } from "./builderHost";
import { BuildFrame, BuildTexts, ChoiceList, Control, Note, Working } from "./parts";
import { useAgentLooks } from "./TeamCard";
import { exampleText } from "./toolTexts";
import type { BuildCardState } from "./useBuildCard";

/**
 * Small tools the agent wrote as code with tests (`nabla_build_tools`). None of it runs before the
 * person's click. Nabla then tests each tool and saves the ones that pass, and the reply tells the
 * agent what is wrong with the others.
 */
export function ToolsCard(props: {
  readonly input: NablaBuildToolsInput;
  readonly card: BuildCardState;
  readonly environmentId: EnvironmentId;
}) {
  const { card } = props;
  const { tools, targetId, question } = props.input;
  const copy = useInlineCardCopy();
  const words = copy.tools;
  const lookOf = useAgentLooks(props.environmentId);
  const saveTool = card.builder?.saveTool;
  const { problem } = card;

  const names = tools.map(({ name }) => name);
  const onlyChanges = tools.every(({ baseVersion }) => baseVersion !== undefined);
  const made = card.reply === null ? null : labelsIn(card.reply, names);
  const picked =
    made === null
      ? (card.picked ?? new Set(tools.map(({ id }) => id)))
      : new Set(tools.filter(({ name }) => made.has(name)).map(({ id }) => id));

  const save = async (saveOne: NonNullable<NablaBuilder["saveTool"]>) => {
    const saved = new Set<string>();
    const reasons: Array<string> = [];
    for (const tool of tools) {
      if (!picked.has(tool.id)) continue;
      const fields = {
        ...studioToolOf(tool),
        ...(targetId === undefined ? {} : { target_agent_id: targetId }),
      };
      try {
        await card.once(`tool:${tool.id}`, () => saveOne(fields));
        saved.add(tool.id);
      } catch (error) {
        // Nabla tested it and said what is wrong, which only the agent can fix. Anything else may
        // go better the next time.
        if (!(error instanceof Error) || typeof error.cause !== "string") throw error;
        reasons.push(`${tool.name}: ${error.cause}`);
      }
    }
    const named = (kept: boolean) =>
      tools.filter(({ id }) => saved.has(id) === kept).map(({ name }) => name);
    return outcomeText(named(true), named(false), reasons);
  };
  const run = saveTool && (() => void card.save(() => save(saveTool)));

  return (
    <BuildFrame
      tool="nabla_build_tools"
      foot={
        card.open ? (
          <CardFoot
            answers={
              card.busy ? (
                <Working word={words.testing} />
              ) : run && problem === null ? (
                <NablaApprovalActions
                  approve={{
                    label: copy.label(onlyChanges ? "Save" : "Create"),
                    onClick: run,
                    disabled: picked.size === 0,
                  }}
                  reject={{ label: copy.skip, onClick: () => card.answer(outcomeText([], names)) }}
                />
              ) : null
            }
          >
            <BuildTexts
              texts={[
                ...(problem?.detail ? [{ title: problem.title, text: problem.detail }] : []),
                ...tools.map((tool) => ({
                  title: tool.name,
                  text: [
                    tool.description,
                    ...tool.tests.map((test) => exampleText(copy, test)),
                  ].join("\n"),
                  code: tool.code,
                })),
              ]}
            />
            {targetId === undefined ? null : (
              <Control label={words.goesTo(lookOf(targetId).name)} name={targetId} menu={null} />
            )}
          </CardFoot>
        ) : undefined
      }
    >
      <ChoiceList
        question={cardText(question, copy.hidden)}
        description={card.open ? words.tested : undefined}
        choices={tools.map(({ id, name, description }) => ({
          value: id,
          label: cardText(name, copy.hidden),
          description: cardText(description, "") || undefined,
        }))}
        picked={picked}
        multiple
        selectedLabel={copy.selected}
        onPick={card.open && !card.busy ? (id) => card.pick(toggled(picked, id)) : undefined}
      />
      {!card.open ? null : run === undefined ? (
        <Note title={copy.notHere} />
      ) : problem === null ? null : (
        <NablaErrorState title={problem.title} onRetry={card.resend ?? run} />
      )}
    </BuildFrame>
  );
}

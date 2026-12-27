import type { NablaToolTest } from "@nabla-engine/contracts";

import type { InlineCardCopy } from "../inlineCard/inlineCardCopy";

const BRIEF = 80;
const brief = (value: unknown) => {
  const text = JSON.stringify(value) ?? "";
  return text.length > BRIEF ? `${text.slice(0, BRIEF)}…` : text;
};

/** A test of a tool as the person reads it: what goes in, and what has to come out. */
export function exampleText({ tools }: InlineCardCopy, test: NablaToolTest) {
  const given = Object.entries(test.arguments).map(([name, value]) => `${name}: ${brief(value)}`);
  const answer =
    test.expect != null
      ? brief(test.expect)
      : test.contains !== undefined
        ? tools.has(brief(test.contains))
        : tools.refuses(brief(test.error));
  return `• ${test.about}\n   ${given.join(", ")} → ${answer}`;
}

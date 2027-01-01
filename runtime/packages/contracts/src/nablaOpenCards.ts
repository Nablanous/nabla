import * as Schema from "effect/Schema";

import { ThreadId, TurnItemId } from "./baseSchemas.ts";
import { ProviderInstanceId } from "./providerInstance.ts";

export const NABLA_OPEN_CARD_MAX_NAMES = 8;
export const NABLA_OPEN_CARD_NAME_MAX_CHARS = 80;
export const NABLA_OPEN_CARD_QUESTION_MAX_CHARS = 200;
export const NABLA_OPEN_CARD_TITLE_MAX_CHARS = 200;

/** Builder card tools that wait for a person's answer (excludes read-only `nabla_build_summary`). */
export const NABLA_OPEN_CARD_TOOLS = [
  "nabla_build_ask",
  "nabla_build_agent",
  "nabla_change_agents",
  "nabla_build_team",
  "nabla_build_workflow",
  "nabla_build_tools",
  "nabla_build_evals",
  "nabla_build_swarm",
  "nabla_build_test",
  "nabla_build_provider",
] as const;

export const NablaOpenCardTool = Schema.Literals(NABLA_OPEN_CARD_TOOLS);
export type NablaOpenCardTool = typeof NablaOpenCardTool.Type;

export const isNablaOpenCardTool = (name: string): name is NablaOpenCardTool =>
  (NABLA_OPEN_CARD_TOOLS as ReadonlyArray<string>).includes(name);

/** One waiting Chat plan or question card returned by `GET /api/nabla/open-cards`. */
export const NablaOpenCard = Schema.Struct({
  itemId: TurnItemId,
  threadId: ThreadId,
  threadTitle: Schema.String.check(Schema.isMaxLength(NABLA_OPEN_CARD_TITLE_MAX_CHARS)),
  instanceId: Schema.NullOr(ProviderInstanceId),
  tool: NablaOpenCardTool,
  names: Schema.Array(
    Schema.String.check(Schema.isMaxLength(NABLA_OPEN_CARD_NAME_MAX_CHARS)),
  ).check(Schema.isMaxLength(NABLA_OPEN_CARD_MAX_NAMES)),
  count: Schema.Int.check(Schema.isGreaterThanOrEqualTo(0)),
  question: Schema.optionalKey(
    Schema.String.check(Schema.isMaxLength(NABLA_OPEN_CARD_QUESTION_MAX_CHARS)),
  ),
  shownAt: Schema.String,
  wroteAfter: Schema.Boolean,
});
export type NablaOpenCard = typeof NablaOpenCard.Type;

export const NablaOpenCardsResponse = Schema.Struct({
  cards: Schema.Array(NablaOpenCard),
});
export type NablaOpenCardsResponse = typeof NablaOpenCardsResponse.Type;

export const NablaOpenCardDismissRequest = Schema.Struct({
  itemId: TurnItemId,
});
export type NablaOpenCardDismissRequest = typeof NablaOpenCardDismissRequest.Type;

export const NablaOpenCardDismissResponse = Schema.Struct({
  itemId: TurnItemId,
  dismissed: Schema.Boolean,
});
export type NablaOpenCardDismissResponse = typeof NablaOpenCardDismissResponse.Type;

import { type EnvironmentId, MessageId } from "@nabla-engine/contracts";

import { newMessageId } from "../lib/utils";
import { AWAY_PREFIX } from "./builder/buildItem";
import { readChatNabla } from "./builder/chatNabla";

/**
 * The id of a message the person writes in a chat. Where they can't press the chat's cards, such as
 * on a computer whose Nabla this one can't ask, the id says so and the message leaves them open
 * (`answerTo`).
 */
export function composerMessageId(environmentId: EnvironmentId): MessageId {
  const id = newMessageId();
  const pressesCards = readChatNabla(environmentId).builder !== null;
  return pressesCards ? id : MessageId.make(`${AWAY_PREFIX}${id}`);
}

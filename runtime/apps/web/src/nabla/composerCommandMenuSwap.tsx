import type { ComposerCommandItem } from "../components/chat/ComposerCommandMenu";
import { laterPart } from "./laterPart";

export type { ComposerCommandItem };

/** Pure DOM option ID helper matching `ComposerCommandMenu.tsx` without loading menu UI at startup. */
export function composerSuggestionOptionId(listId: string, itemId: string): string {
  return `${listId}-${encodeURIComponent(JSON.stringify(itemId))}`;
}

export const ComposerCommandMenu = laterPart(
  () =>
    import("../components/chat/ComposerCommandMenu").then((module) => module.ComposerCommandMenu),
  { ahead: 1 },
);

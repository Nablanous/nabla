import { useRouter } from "@tanstack/react-router";

import type { AppRouter } from "../../router";

let chat: AppRouter | null = null;

/** The router of Nabla's Chat tab, from the start of its runtime on. */
export function setChatRouter(router: AppRouter | null): void {
  chat = router;
}

/**
 * The router a card opens a conversation or a Nabla view with. A card can also stand in Inbox, in a
 * framed page whose own router shows nothing but that card (D912).
 */
export function useChatRouter(): AppRouter {
  const own = useRouter();
  return chat ?? own;
}

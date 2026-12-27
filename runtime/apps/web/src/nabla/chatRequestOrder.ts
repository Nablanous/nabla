/**
 * The requests that move the Chat (an agent or a build draft from Agent Hub, a thread or view
 * Nabla names, a computer Connect opens) share one order: each takes a turn, and only the newest
 * may still act, so one that waited cannot undo a newer pick such as a computer just opened.
 */
export function makeChatRequestOrder(): () => () => boolean {
  let latest = 0;
  return () => {
    const turn = ++latest;
    return () => turn === latest;
  };
}

export const takeChatRequest = makeChatRequestOrder();

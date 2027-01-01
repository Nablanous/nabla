import { CommandId, GuestMessageId, GuestShareId, type ThreadId } from "@nabla-engine/contracts";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";

import type { OrchestratorV2Shape } from "../orchestration-v2/Orchestrator.ts";

/** Submit through a redeemed share so the guest attribution is server-issued. */
export const submitGuestMessage = Effect.fn("GuestMessageTestkit.submitGuestMessage")(function* (
  dispatch: OrchestratorV2Shape["dispatch"],
  threadId: ThreadId,
) {
  const guestMessageId = GuestMessageId.make("guest-message");
  const shareId = GuestShareId.make("share");
  yield* dispatch({
    type: "thread.guest-share.open",
    commandId: CommandId.make("open"),
    threadId,
    shareId,
    host: "env.nabla-engine.test",
    expiresAt: DateTime.formatIso(DateTime.add(yield* DateTime.now, { hours: 1 })),
  });
  yield* dispatch({
    type: "thread.guest-share.redeem",
    commandId: CommandId.make("redeem"),
    threadId,
    shareId,
    guestName: "Sam",
  });
  yield* dispatch({
    type: "thread.guest-message.submit",
    commandId: CommandId.make("submit"),
    threadId,
    shareId,
    guestMessageId,
    text: "Open Paint",
  });
  return guestMessageId;
});

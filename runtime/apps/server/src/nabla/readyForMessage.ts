import type { ThreadId } from "@nabla-engine/contracts";
import { McpProviderSessions } from "@nabla-engine/provider-core/server/McpProviderSessions";
import type {
  ProviderAdapterV2SessionRuntime,
  ProviderAdapterV2TurnInput,
} from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Effect from "effect/Effect";
import * as Fiber from "effect/Fiber";
import * as Option from "effect/Option";

import { withInlineContext } from "../orchestration-v2/ContextHandoffDelivery.ts";
import { BrowserWarmUp } from "./browser/BrowserWarmUp.ts";
import { ComputerUse } from "./computer/ComputerUse.ts";

const withNote = (input: ProviderAdapterV2TurnInput, note: string): ProviderAdapterV2TurnInput => {
  if (note === "") return input;
  const { text } = input.message;
  const { inlineContextLength: ahead = 0 } = input;
  // What stands ahead of the person's words already is marked off from them.
  const told = ahead === 0 ? withInlineContext(note, text) : `${note}\n\n${text}`;
  return {
    ...input,
    message: { ...input.message, text: told },
    inlineContextLength: ahead + told.length - text.length,
  };
};

/**
 * What a message means for an agent that may use the computer or the browser. It is told which
 * words are programs here, as it otherwise looks for an app it does not know among files and
 * online services. The browser starts once the agent has the message, while it thinks.
 */
export const makeReadyForMessage = Effect.gen(function* () {
  const browser = yield* Effect.serviceOption(BrowserWarmUp);
  const computerUse = yield* Effect.serviceOption(ComputerUse);
  const mcpSessions = yield* Effect.serviceOption(McpProviderSessions);
  return Effect.fn("readyForMessage")(function* (
    session: ProviderAdapterV2SessionRuntime,
    threadId: ThreadId,
    message: string,
  ) {
    // A command is one only at the very start of a message.
    if (Option.isNone(mcpSessions) || message.trimStart().startsWith("/")) return session;
    const may = (yield* mcpSessions.value.read(threadId))?.capabilities;
    const warmUp =
      Option.isSome(browser) && may?.has("preview") === true
        ? browser.value.expect(message)
        : Effect.void;
    // Starting the turn takes longer than this, so it costs no time.
    const note = yield* Effect.forkDetach(
      Option.isSome(computerUse) && may?.has("computer") === true
        ? computerUse.value.noteFor(message)
        : Effect.succeed(""),
    );
    const startTurn: typeof session.startTurn = (input) =>
      input.resume === true
        ? session.startTurn(input)
        : Fiber.join(note).pipe(
            Effect.flatMap((text) => session.startTurn(withNote(input, text))),
            Effect.tap(warmUp),
          );
    return { ...session, startTurn };
  });
});

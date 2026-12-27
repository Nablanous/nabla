import { assert, it } from "@effect/vitest";
import { ThreadId } from "@nabla-engine/contracts";
import * as McpProviderSessions from "@nabla-engine/provider-core/server/McpProviderSessions";
import type {
  ProviderAdapterV2SessionRuntime,
  ProviderAdapterV2TurnInput,
} from "@nabla-engine/provider-core/server/ProviderAdapter";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";

import * as BrowserWarmUp from "./browser/BrowserWarmUp.ts";
import * as ComputerUse from "./computer/ComputerUse.ts";
import { makeReadyForMessage } from "./readyForMessage.ts";

const NOTE = "Note: Excel is a program.";
const ORDER = "Add a row in Excel";

/** What a provider gets of a turn, by its text and by how much of that is not the person's. */
const sent = Effect.fn("test.sent")(function* (
  message: string,
  turn: Partial<ProviderAdapterV2TurnInput> = {},
  capabilities: ReadonlyArray<string> = ["nabla", "computer"],
) {
  const turns: Array<ProviderAdapterV2TurnInput> = [];
  const warmed: Array<number> = [];
  const session = {
    startTurn: (input: ProviderAdapterV2TurnInput) => Effect.sync(() => void turns.push(input)),
  } as unknown as ProviderAdapterV2SessionRuntime;
  const readyForMessage = yield* makeReadyForMessage.pipe(
    Effect.provide(
      Layer.mergeAll(
        Layer.mock(BrowserWarmUp.BrowserWarmUp)({
          expect: () => Effect.sync(() => void warmed.push(turns.length)),
        }),
        Layer.mock(ComputerUse.ComputerUse)({
          noteFor: (text) => Effect.succeed(text.includes("Excel") ? NOTE : ""),
        }),
        Layer.mock(McpProviderSessions.McpProviderSessions)({
          read: () => Effect.succeed({ capabilities: new Set(capabilities) } as never),
        }),
      ),
    ),
  );
  const told = yield* readyForMessage(session, ThreadId.make("thread-1"), message);
  yield* told.startTurn({ message: { text: message }, ...turn } as ProviderAdapterV2TurnInput);
  return { text: turns[0]?.message.text, ahead: turns[0]?.inlineContextLength, warmed };
});

it.effect("puts the note ahead of the person's words, and marks them off", () =>
  Effect.gen(function* () {
    const { text, ahead } = yield* sent(ORDER);
    assert.strictEqual(text, `${NOTE}\n\nUser message:\n${ORDER}`);
    assert.strictEqual(text?.slice(ahead), ORDER);
  }),
);

it.effect("goes before what is already ahead of a message", () =>
  Effect.gen(function* () {
    const context = "Earlier in this chat: hello.\n\nUser message:\n";
    const { text, ahead } = yield* sent(ORDER, {
      message: { text: `${context}${ORDER}` } as ProviderAdapterV2TurnInput["message"],
      inlineContextLength: context.length,
    });
    assert.strictEqual(text, `${NOTE}\n\n${context}${ORDER}`);
    assert.strictEqual(text?.slice(ahead), ORDER);
  }),
);

it.effect("leaves a turn as it is that needs no note", () =>
  Effect.gen(function* () {
    const plain = (text: string) => ({ text, ahead: undefined, warmed: [] });
    assert.deepStrictEqual(yield* sent("Fix the test"), plain("Fix the test"));
    // A command is one only at the very start.
    assert.deepStrictEqual(yield* sent(`/loop ${ORDER}`), plain(`/loop ${ORDER}`));
    assert.deepStrictEqual(yield* sent(ORDER, { resume: true }), plain(ORDER));
    assert.deepStrictEqual(yield* sent(ORDER, {}, ["nabla"]), plain(ORDER));
  }),
);

it.effect("has the browser started once the agent has the message", () =>
  Effect.gen(function* () {
    const { warmed } = yield* sent(ORDER, {}, ["nabla", "preview"]);
    assert.deepStrictEqual(warmed, [1]);
    assert.deepStrictEqual((yield* sent(ORDER, { resume: true }, ["preview"])).warmed, []);
  }),
);

// @effect-diagnostics nodeBuiltinImport:off -- Reads files for code that runs outside Effect.
import * as NodeFSP from "node:fs/promises";
import * as NodePath from "node:path";

import { constVoid } from "effect/Function";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as PubSub from "effect/PubSub";
import type * as Scope from "effect/Scope";
import * as Stream from "effect/Stream";

/** An address, the word for a page or for what shows it, or a site everyone calls by its name. */
const PAGES = new RegExp(
  [
    String.raw`https?://|\bwww\.|\blocalhost\b|\b\d{1,3}(?:\.\d{1,3}){3}:\d`,
    String.raw`\b[\w-]+\.(?:com|net|org|io|dev|app|ai|kr|jp|co)\b`,
    String.raw`\b(?:browser|home ?page|web ?(?:page|site)|site)s?\b|\b(?:google|naver|youtube)\b`,
    "브라우저|사이트|웹 ?페이지|홈페이지|네이버|구글|유튜브",
  ].join("|"),
  "iu",
);

export const speaksOfPages = (message: string) => PAGES.test(message);

/**
 * Tells the engine's browser that an agent is likely to open a page. Its first start of the day
 * takes seconds, which then pass while the agent still thinks.
 */
export class BrowserWarmUp extends Context.Service<
  BrowserWarmUp,
  {
    readonly expect: (message: string) => Effect.Effect<void>;
    /** One entry for each message that speaks of pages, from subscription on. */
    readonly expected: Effect.Effect<PubSub.Subscription<void>, never, Scope.Scope>;
  }
>()("@nabla-engine/server/nabla/browser/BrowserWarmUp") {}

export const layer = Layer.effect(
  BrowserWarmUp,
  Effect.gen(function* () {
    const messages = yield* PubSub.sliding<void>(1);
    return BrowserWarmUp.of({
      expect: Effect.fn("BrowserWarmUp.expect")(function* (message) {
        if (speaksOfPages(message)) yield* PubSub.publish(messages, undefined);
      }),
      expected: PubSub.subscribe(messages),
    });
  }),
);

/** Reads Playwright's bundles, as the first `require` of them holds the engine up for a second. */
export const readAhead = async (packageJson: string) => {
  const bundles = ["coreBundle.js", "utilsBundle.js"].map((name) =>
    NodePath.join(NodePath.dirname(packageJson), "lib", name),
  );
  await Promise.all(bundles.map((path) => NodeFSP.readFile(path).catch(constVoid)));
};

/** Runs `warm` for every message that speaks of pages. It only saves time, so it may fail. */
export const warmWhenExpected = Effect.fn("warmWhenExpected")(function* (
  warm: () => Promise<void>,
) {
  const warmUp = yield* Effect.serviceOption(BrowserWarmUp);
  if (Option.isNone(warmUp)) return;
  yield* Stream.fromSubscription(yield* warmUp.value.expected).pipe(
    Stream.runForEach(() => Effect.promise(() => warm().catch(constVoid))),
    Effect.forkScoped,
  );
});

// @effect-diagnostics nodeBuiltinImport:off - the lifeline reads a Node stream.
import * as NodeEvents from "node:events";
import * as NodeStream from "node:stream";

import * as NodeCrypto from "@effect/platform-node/NodeCrypto";
import * as NodeServices from "@effect/platform-node/NodeServices";
import { expect, it } from "@effect/vitest";
import * as NetService from "@nabla-engine/shared/Net";
import * as Effect from "effect/Effect";
import * as Exit from "effect/Exit";
import * as Fiber from "effect/Fiber";
import * as Layer from "effect/Layer";
import * as Ref from "effect/Ref";
import * as TestConsole from "effect/testing/TestConsole";
import { Command } from "effect/cli";
import { describe } from "vite-plus/test";

import { makeCli } from "../binCli.ts";
import * as StdinLifeline from "./stdinLifeline.ts";

const EVENTS = ["data", "end", "close", "error"] as const;
const listeners = (input: NodeStream.PassThrough) =>
  EVENTS.reduce((count, event) => count + input.listenerCount(event), 0);

const helpOf = (command: string) =>
  Effect.gen(function* () {
    yield* Command.runWith(makeCli(), { version: "0.0.0" })([command, "--help"]);
    return (yield* TestConsole.logLines).join("\n");
  }).pipe(
    Effect.provide(
      Layer.mergeAll(
        NodeServices.layer,
        NodeCrypto.layer,
        NetService.layer,
        Layer.fresh(TestConsole.layer),
      ),
    ),
  );

describe("serve's stdin lifeline", () => {
  it.effect("ends the server when its input closes, running the server's finalizers", () =>
    Effect.gen(function* () {
      const input = new NodeStream.PassThrough();
      const finalized = yield* Ref.make(false);
      const server = Effect.never.pipe(Effect.ensuring(Ref.set(finalized, true)));
      const fiber = yield* Effect.forkChild(server.pipe(StdinLifeline.endWithInput(true, input)));
      yield* Effect.yieldNow;

      // The supervisor never writes; whatever arrives is read and dropped, and stops nothing.
      const read = NodeEvents.EventEmitter.once(input, "data");
      input.write("ignored\n");
      yield* Effect.promise(() => read);
      expect(fiber.pollUnsafe()).toBeUndefined();

      input.end();
      const exit = yield* Fiber.await(fiber);
      expect(Exit.hasInterrupts(exit)).toBe(true);
      expect(yield* Ref.get(finalized)).toBe(true);
      expect(listeners(input)).toBe(0);
    }),
  );

  it.effect("counts a destroyed or already finished input at once", () =>
    Effect.gen(function* () {
      const destroyed = new NodeStream.PassThrough();
      destroyed.destroy();
      const fromDestroyed = yield* Effect.never.pipe(
        StdinLifeline.endWithInput(true, destroyed),
        Effect.exit,
      );
      expect(Exit.hasInterrupts(fromDestroyed)).toBe(true);

      const finished = new NodeStream.PassThrough();
      finished.end();
      finished.resume();
      yield* Effect.promise(() => NodeStream.promises.finished(finished));
      const fromFinished = yield* Effect.never.pipe(
        StdinLifeline.endWithInput(true, finished),
        Effect.exit,
      );
      expect(Exit.hasInterrupts(fromFinished)).toBe(true);
    }),
  );

  it.effect("leaves the server alone without the flag", () =>
    Effect.gen(function* () {
      const input = new NodeStream.PassThrough();
      const fiber = yield* Effect.forkChild(
        Effect.never.pipe(StdinLifeline.endWithInput(false, input)),
      );
      yield* Effect.yieldNow;
      expect(listeners(input)).toBe(0);
      input.end();
      input.resume();
      yield* Effect.promise(() => NodeStream.promises.finished(input));
      expect(fiber.pollUnsafe()).toBeUndefined();
      yield* Fiber.interrupt(fiber);
    }),
  );

  it.effect("stops watching the input once the server ends on its own", () =>
    Effect.gen(function* () {
      const input = new NodeStream.PassThrough();
      expect(yield* Effect.succeed("done").pipe(StdinLifeline.endWithInput(true, input))).toBe(
        "done",
      );
      expect(listeners(input)).toBe(0);
    }),
  );

  it.effect("is a serve flag only", () =>
    Effect.gen(function* () {
      expect(yield* helpOf("serve")).toContain("--exit-on-stdin-eof");
      expect(yield* helpOf("start")).not.toContain("--exit-on-stdin-eof");
    }),
  );
});

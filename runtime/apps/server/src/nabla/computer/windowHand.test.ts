import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";

import { makeWindowHand } from "./windowHand.ts";
import type { HandResult } from "./windowHandProgram.ts";

it.layer(NodeServices.layer, { excludeTestServices: true })("WindowHand", (it) => {
  // It asks Windows itself, which is not there on other systems.
  it.effect.skipIf(HostProcess.Platform.defaultValue() !== "win32")(
    "reaches Windows from a process of its own, and touches no window but the one meant",
    () =>
      Effect.gen(function* () {
        const fs = yield* FileSystem.FileSystem;
        const home = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-window-hand-" });
        const hand = yield* makeWindowHand({ home });
        const gone: HandResult = { ok: false, code: "window_target_not_found" };
        // Windows numbers its windows from a higher number on.
        const window = { id: 1, pid: process.pid };
        assert.deepInclude(yield* hand.use(window, { hand: "show", args: {} }), gone);
        const text = { text: "Kim", into: { frame: { x: 0, y: 0, w: 10, h: 10 } } };
        assert.deepInclude(yield* hand.use(window, { hand: "type", args: text }), gone);
      }),
  );

  it.effect("says so when it cannot be started", () =>
    Effect.gen(function* () {
      const fs = yield* FileSystem.FileSystem;
      const home = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-window-hand-" });
      const hand = yield* makeWindowHand({ home });
      const shown = yield* hand.warm.pipe(
        Effect.andThen(hand.use({ id: 1, pid: 1 }, { hand: "show", args: {} })),
        Effect.provideService(HostProcess.ExecutablePath, `${home}/missing`),
      );
      assert.deepStrictEqual(shown, { ok: false, code: "hand_missing" });
    }),
  );
});

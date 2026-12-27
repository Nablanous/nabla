import * as NodeServices from "@effect/platform-node/NodeServices";
import { assert, it } from "@effect/vitest";
import * as HostProcess from "@nabla-engine/shared/HostProcess";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";

import { WindowsVerbatimSpawn } from "../../process/windowsVerbatimSpawn.ts";
import { makeStartProgram } from "./startProgram.ts";

const harness = Effect.fn("test.startProgram")(function* () {
  const fs = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const root = yield* fs.makeTempDirectoryScoped({ prefix: "nabla-engine-start-program-" });
  const menu = path.join(root, "roaming", "Microsoft", "Windows", "Start Menu", "Programs");
  yield* fs.makeDirectory(path.join(menu, "Chat"), { recursive: true });
  yield* fs.writeFileString(path.join(menu, "Chat", "Discord.lnk"), "");
  const spawned: Array<ReadonlyArray<string>> = [];
  const start = yield* makeStartProgram.pipe(
    Effect.provideService(HostProcess.Environment, {
      SYSTEMROOT: "C:\\Windows",
      APPDATA: path.join(root, "roaming"),
      ProgramData: path.join(root, "missing"),
    }),
    Effect.provideService(WindowsVerbatimSpawn, (command, args) =>
      Effect.sync(() => {
        spawned.push([command, ...args]);
      }),
    ),
  );
  return { start, spawned, shortcut: path.join(menu, "Chat", "Discord.lnk") };
});

it.layer(NodeServices.layer)("startProgram", (it) => {
  it.effect("asks Explorer for a program, so it does not end with Nabla", () =>
    Effect.gen(function* () {
      const { start, spawned } = yield* harness();
      yield* start({ name: "Paint, Classic", launch_path: "C:\\Paint, Classic\\paint.exe" });
      yield* start({ name: "Tool", launch_path: '"C:\\My Tools\\tool.exe"' });
      assert.deepStrictEqual(spawned, [
        ["C:\\Windows\\explorer.exe", '"C:\\Paint, Classic\\paint.exe"'],
        ["C:\\Windows\\explorer.exe", '"C:\\My Tools\\tool.exe"'],
      ]);
    }),
  );

  it.effect("opens the shortcut of an app that starts with arguments", () =>
    Effect.gen(function* () {
      const { start, spawned, shortcut } = yield* harness();
      const arguments_ = "--processStart Discord.exe";
      yield* start({ name: "Discord", launch_path: `"C:\\Discord\\Update.exe" ${arguments_}` });
      yield* start({ name: "Unlisted", launch_path: `C:\\App\\Update.exe ${arguments_}` });
      assert.deepStrictEqual(
        spawned.map(([, target]) => target),
        [`"${shortcut}"`, '"C:\\App\\Update.exe"'],
      );
    }),
  );

  it.effect("starts nothing but programs", () =>
    Effect.gen(function* () {
      const { start, spawned } = yield* harness();
      const error = yield* Effect.flip(
        start({ name: "Notes", launch_path: "C:\\Users\\me\\notes.html" }),
      );
      assert.include(error.message, "cannot start Notes");
      assert.deepStrictEqual(spawned, []);
    }),
  );
});
